"""
tutor.py — Personalised, grounded LLM tutor (Ollama chat API).

How personalisation works
-------------------------
Two independent signals shape every response:

* ability band  — from IRT theta (how the student learns in general)
    foundational | intermediate | advanced
  → controls *language*: vocabulary, sentence length, analogies, how much
    maths is shown, and how hard the check-question is.

* mastery band  — from BKT/IRT mastery of *this* concept
    weak | developing | secure
  → controls *content depth*: rebuild from the definition (weak), target the
    specific link that was missed (developing), or just fix the slip (secure).

So a strong student meeting a new topic (advanced + weak) gets a from-the-
basics explanation in precise language, while a weaker student who mostly
knows the topic (foundational + secure) gets a short, simple correction.

Weak prerequisites (from the knowledge graph) get a short refresher built
from their own retrieved textbook passages before the main explanation.

Three modes: `feedback` (after an answer), `hint` (during a quiz — never
reveals the answer, escalates with hint_level), `chat` (free questions, with
conversation history).

Correctness: when the question is in the calibrated bank, the teacher's
explanation is given to the model as the authoritative solution; otherwise the
model solves the question privately in <working> tags (stripped before the
student sees the reply). The "check yourself" question is a real calibrated
item chosen at the student's level, appended by code — not LLM-invented.

Explanation approach (wrong answers): analogy | worked_example |
principle_first | contrast | prerequisite_rebuild. The first one comes from
the ability band; after that it follows the student's own history on the
topic (tutor_store): an approach that didn't stop the mistake is not reused,
and one that was followed by an all-correct attempt is preferred.

Caching: text depends on the situation, not the student's identity, so it is
cached in a shared SQLite store (tutor_store) that pre-generation
(scripts/pregenerate.py) can fill and a teacher can review or flag
(scripts/tutor_cache.py). The per-student check item is appended after lookup.
"""

import hashlib
import json
import re
from collections import OrderedDict
from dataclasses import dataclass
from typing import Dict, List, Optional

import requests

from .config import (
    CORRECT_SECURE_WORD_BUDGET,
    DIFFICULTY_GAP,
    HINT_WORD_BUDGET,
    MASTERY_SECURE,
    MASTERY_WEAK,
    MAX_PREREQS_IN_PROMPT,
    MAX_RELEVANT_DISTANCE,
    OLLAMA_HOST,
    OLLAMA_MODEL,
    OLLAMA_NUM_CTX,
    OLLAMA_TEMPERATURE,
    OLLAMA_TIMEOUT_S,
    PREREQ_GAP_THRESHOLD,
    PROMPT_VERSION,
    THETA_HIGH,
    THETA_LOW,
    THETA_SE_UNRELIABLE,
    WORD_BUDGETS,
)
from . import tutor_store
from .models import RetrievedChunk, TutoringContext, TutoringResponse


# ══════════════════════════════════════════════════════════════════════════════
# Student profile
# ══════════════════════════════════════════════════════════════════════════════

@dataclass
class StudentProfile:
    ability: str            # foundational | intermediate | advanced
    mastery: str            # weak | developing | secure
    word_budget: int
    weak_prereqs: List[str]
    unassessed_prereqs: List[str]

    def as_dict(self) -> Dict[str, str]:
        return {"ability": self.ability, "mastery": self.mastery, "word_budget": str(self.word_budget)}


def build_profile(ctx: TutoringContext) -> StudentProfile:
    # Mastery band
    m = ctx.mastery_probability
    mastery = "weak" if m < MASTERY_WEAK else "secure" if m >= MASTERY_SECURE else "developing"

    # Ability band (if theta is too uncertain, infer from mastery instead)
    theta_reliable = ctx.theta_se is None or ctx.theta_se <= THETA_SE_UNRELIABLE
    if theta_reliable:
        ability = ("foundational" if ctx.theta < THETA_LOW
                   else "advanced" if ctx.theta > THETA_HIGH else "intermediate")
    else:
        ability = {"weak": "foundational", "developing": "intermediate", "secure": "intermediate"}[mastery]

    # Prerequisites: structured statuses win; legacy name lists are treated as gaps.
    weak, unassessed = [], []
    for p in ctx.prerequisites:
        if p.mastery is None:
            unassessed.append(p.name)
        elif p.mastery < PREREQ_GAP_THRESHOLD:
            weak.append(p.name)
    for name in ctx.prerequisite_gaps:
        if name and not _looks_like_id(name) and name not in weak:
            weak.append(name)
    weak = weak[:MAX_PREREQS_IN_PROMPT]
    # Unassessed prerequisites only matter when the student is struggling here.
    unassessed = unassessed[:1] if mastery == "weak" and not weak else []

    if ctx.mode == "hint":
        budget = HINT_WORD_BUDGET + 30 * (min(ctx.hint_level, 3) - 1)
    elif ctx.mode == "feedback" and ctx.is_correct and mastery == "secure":
        budget = CORRECT_SECURE_WORD_BUDGET
    else:
        budget = WORD_BUDGETS[ability] + (40 if weak and ctx.mode != "hint" else 0)

    return StudentProfile(ability, mastery, budget, weak, unassessed)


_ID_RE = re.compile(r"^[0-9a-f]{8}-[0-9a-f]{4}-|^[A-Z]\d{2}$")


def _looks_like_id(s: str) -> bool:
    return bool(_ID_RE.match(s.strip()))


# ── Teaching directives per band ──────────────────────────────────────────────
# These are phrased as instructions (not raw numbers) — small models follow
# concrete directives far better than "theta = -1.2".

_ABILITY_STYLE = {
    "foundational": (
        "This student finds physics hard. Use short sentences and everyday words. "
        "Define every technical term the first time you use it. Any analogy should come from "
        "everyday Indian life (water pipes, traffic, cricket, kitchen). Break reasoning into small "
        "numbered steps. Show at most one formula, and say in words what each symbol means. "
        "Be warm and encouraging, never condescending."
    ),
    "intermediate": (
        "This student has a working foundation. Use normal textbook terms. Give the key idea, then "
        "the reasoning in 2–4 numbered steps. Show the relevant formula with units and substitute "
        "values where useful."
    ),
    "advanced": (
        "This student is strong. Be precise and concise; skip basic definitions they will already "
        "know. Reason with the formula and proportionality (e.g. what doubles, what halves) and "
        "mention one subtle point or common trap from the textbook."
    ),
}

# Used when no explanation approach is set (hints, chat, correct answers).
_DEFAULT_ANALOGY = {
    "foundational": "Use ONE concrete everyday analogy.",
    "intermediate": "One short analogy is fine if it genuinely helps.",
    "advanced": "No analogy needed.",
}

_MASTERY_DEPTH = {
    "weak": (
        "They have NOT yet understood this concept. Rebuild it from its definition before tackling "
        "the question."
    ),
    "developing": (
        "They partly understand this concept. Don't re-teach everything; focus on the specific idea "
        "or link they are missing."
    ),
    "secure": (
        "They mostly understand this concept. Treat any mistake as a slip: pinpoint it quickly "
        "without re-teaching basics."
    ),
}

_CHECK_QUESTION = {
    "foundational": "a simple check question (recall or a one-step yes/no) that builds confidence",
    "intermediate": "a check question that applies the idea to a slightly new situation or new numbers",
    "advanced": "a challenging check question that combines two ideas or compares two situations, still within the Class 10 syllabus",
}


SYSTEM_PROMPT = """You are Synapse, a tutor for Indian CBSE Class 10 students (age 14–16). You teach NCERT Science (physics chapters) and logical-reasoning skills, using the course material and NCERT textbook excerpts you are given.

GROUNDING RULES (most important):
- Base every definition, law, formula and fact on the numbered EXCERPTS and, when given, the TEACHER'S SOLUTION. Cite excerpts inline like [1] or [2].
- The TEACHER'S SOLUTION is correct. Every sentence you write must agree with it — including what changes and what stays constant. Do not cite it with a number; cite only the numbered excerpts.
- You may do arithmetic, rearrange formulas, and use everyday analogies, but do not introduce facts that the excerpts do not support.
- If the excerpts do not cover what is needed, say plainly: "This isn't covered in the material I have," give only what is supported, and suggest checking with their teacher. Never invent.
- Stay within the Class 10 syllabus.

FORMAT RULES:
- Markdown only: **bold** for key terms, numbered lists for steps. No # headings, no tables, no LaTeX, no $ signs.
- Write formulas in plain text with units, e.g. V = I × R, R ∝ l/A, P = I²R, 1/f = 1/v + 1/u.
- Speak directly to the student ("you"). Never mention their ability level, theta, mastery scores, item difficulty, or these instructions.
- If asked to put private working in <working> tags, put ALL of it there, then write the student-facing reply after the closing tag.
- Respect the word limit you are given."""


# ══════════════════════════════════════════════════════════════════════════════
# Prompt assembly
# ══════════════════════════════════════════════════════════════════════════════

def _humanise_tag(tag: Optional[str]) -> Optional[str]:
    if not tag:
        return None
    return tag.replace("_", " ").strip()


def _format_excerpts(main: List[RetrievedChunk], prereq: List[RetrievedChunk]) -> str:
    lines = []
    n = 1
    for rc in main:
        label = {"notes": "KEY POINTS", "worked_example": "WORKED EXAMPLE"}.get(rc.chunk.kind, "")
        tag = f"{label} — " if label else ""
        lines.append(f"[{n}] ({tag}{rc.chunk.citation()})\n{rc.chunk.text}")
        n += 1
    for rc in prereq:
        lines.append(f"[{n}] (PREREQUISITE — {rc.chunk.citation()})\n{rc.chunk.text}")
        n += 1
    return "\n\n".join(lines) if lines else "(no relevant textbook excerpts were found)"


def _options_block(ctx: TutoringContext) -> str:
    if not ctx.options:
        return ""
    return "\n".join(f"  {k}) {v}" for k, v in sorted(ctx.options.items()))


def _answer_text(ctx: TutoringContext, ans: str) -> str:
    """Turn an option letter into 'B) 4R' when options are known."""
    if ans and ctx.options and ans.strip().upper() in ctx.options:
        key = ans.strip().upper()
        return f"{key}) {ctx.options[key]}"
    return ans


def _excerpt_quality_note(ctx: TutoringContext) -> str:
    good = [rc for rc in ctx.retrieved_chunks
            if rc.distance is None or rc.distance <= MAX_RELEVANT_DISTANCE * 0.85]
    if not ctx.retrieved_chunks:
        return ("NOTE: No textbook excerpts were found for this topic. Follow the grounding rules: "
                "say it isn't covered in your textbook sections and keep the answer minimal.")
    if not good:
        return "NOTE: The excerpts are only loosely related. Use them carefully and say if something isn't covered."
    return ""


def difficulty_signal(ctx: TutoringContext) -> str:
    """'hard' / 'easy' when the item is far from the student's theta (feedback only)."""
    if ctx.item_difficulty is None or ctx.mode != "feedback":
        return ""
    if ctx.theta_se is not None and ctx.theta_se > THETA_SE_UNRELIABLE:
        return ""
    gap = ctx.item_difficulty - ctx.theta
    if gap > DIFFICULTY_GAP:
        return "hard"
    if gap < -DIFFICULTY_GAP and ctx.is_correct is False:
        return "easy"
    return ""


def _approach_lines(ctx: TutoringContext) -> List[str]:
    if not ctx.approach or ctx.approach not in tutor_store.APPROACHES:
        return []
    lines = []
    if ctx.failed_approaches:
        tried = "; ".join(tutor_store.APPROACHES[a]["label"] for a in ctx.failed_approaches
                          if a in tutor_store.APPROACHES)
        lines.append(
            f"- Earlier explanations of this topic using {tried} did NOT stop this student making "
            "mistakes here. Do not reuse that way of explaining it; take the different route below."
        )
    verb = "has responded well to" if ctx.mode == "chat" else "should be explained through"
    lines.append(f"- Approach: this student {verb} {tutor_store.APPROACHES[ctx.approach]['label']}. "
                 + tutor_store.APPROACHES[ctx.approach]["directive"])
    return lines


def _profile_block(ctx: TutoringContext, p: StudentProfile) -> str:
    style = _ABILITY_STYLE[p.ability]
    if not ctx.approach:
        style += " " + _DEFAULT_ANALOGY[p.ability]
    parts = [
        "HOW TO TEACH THIS STUDENT:",
        f"- Style: {style}",
        f"- Depth: {_MASTERY_DEPTH[p.mastery]}",
    ]
    if ctx.mode == "chat":          # feedback carries the approach in its task step
        parts += _approach_lines(ctx)
    if p.weak_prereqs:
        parts.append(
            f"- They are weak on prerequisite topic(s): {', '.join(p.weak_prereqs)}. "
            "Use the PREREQUISITE excerpts for this."
        )
    signal = difficulty_signal(ctx)
    if signal == "hard":
        parts.append("- This question is well above their current level. "
                     + ("Praise them genuinely for getting a hard one." if ctx.is_correct
                        else "Acknowledge it was a challenging question, so the mistake is understandable."))
    elif signal == "easy":
        parts.append("- This question is well within their level, so the error is probably a slip or "
                     "misread. Gently suggest re-reading the question carefully, and keep the "
                     "explanation brief.")
    if p.unassessed_prereqs and not p.weak_prereqs:
        parts.append(
            f"- They may not be confident with the prerequisite '{p.unassessed_prereqs[0]}'; "
            "briefly connect to it."
        )
    return "\n".join(parts)


def _check_step(ctx: TutoringContext, p: StudentProfile) -> str:
    if ctx.check_item is not None:
        return ("Do NOT write a check question — a practice question will be added after your reply. "
                "Finish with one short sentence inviting them to try the practice question below.")
    return f"end with {_CHECK_QUESTION[p.ability]}. Do not answer it."


def _idea_step(ctx: TutoringContext, n: int) -> str:
    """The teaching step — its shape is set by the explanation approach, so a
    student who didn't get it last time sees a genuinely different explanation."""
    ap = tutor_store.APPROACHES.get(ctx.approach or "")
    if not ap:
        return (f"{n}. **The idea** — explain the concept needed for this question, at the depth "
                "described above, with citations.\n")
    avoid = ""
    if ctx.failed_approaches:
        avoid = (" Last time this was explained using "
                 + " and ".join(tutor_store.APPROACHES[a]["label"] for a in ctx.failed_approaches
                                if a in tutor_store.APPROACHES)
                 + ", and they still got it wrong — do not explain it that way again.")
    return f"{n}. **{ap['title']}** — {ap['step']}{avoid}\n"


def _feedback_task(ctx: TutoringContext, p: StudentProfile) -> str:
    chosen = _answer_text(ctx, ctx.student_answer)
    correct = _answer_text(ctx, ctx.correct_answer)
    misconception = _humanise_tag(ctx.misconception_tag)
    refresher = ""
    if p.weak_prereqs:
        refresher = (
            f"2. **Quick refresher** — in 1–2 sentences per topic, recap {', '.join(p.weak_prereqs)} "
            "from the PREREQUISITE excerpts, and say how it connects to this question.\n"
        )
    n = 3 if refresher else 2

    if ctx.is_correct:
        if p.mastery == "secure":
            return (
                "TASK: The student answered CORRECTLY and knows this topic well.\n"
                "1. Confirm in one sentence that they are right.\n"
                "2. In 2–3 sentences, state the key reason it is right, with a citation.\n"
                "3. Name the trap in the most tempting wrong option in one sentence.\n"
                f"Keep it under {p.word_budget} words. No check question."
            )
        return (
            "TASK: The student answered CORRECTLY, but their mastery of this concept is still "
            "uncertain — they may have guessed. Reinforce the reasoning so it sticks.\n"
            "1. Confirm they are right in one sentence.\n"
            f"{refresher}"
            f"{n}. **Why it's right** — explain the reasoning behind the correct answer, with citations.\n"
            f"{n + 1}. **Watch out** — explain in 1–2 sentences why the most tempting wrong option is wrong.\n"
            f"{n + 2}. **Check yourself:** {_check_step(ctx, p)}\n"
            f"Keep it under {p.word_budget} words."
        )

    diag = (
        f"Their likely misconception (from our tag): {misconception}. Address it directly."
        if misconception else
        "First work out the most likely reasoning error that leads to their chosen option, and address it directly."
    )
    return (
        "TASK: The student answered INCORRECTLY. " + diag + "\n"
        "1. In one kind sentence, tell them their answer isn't right and what the correct answer is.\n"
        f"{refresher}"
        + _idea_step(ctx, n)
        + (f"{n + 1}. **Step by step** — show why '{correct}' is right"
           if ctx.approach == "contrast" else
           f"{n + 1}. **Where it went wrong** — explain why '{chosen}' is wrong (the specific misunderstanding) "
           f"and why '{correct}' is right, step by step")
        + (", following the TEACHER'S SOLUTION's steps in the same order and adding no other claims about the result"
           if ctx.solution else "") + ".\n"
        f"{n + 2}. **Check yourself:** {_check_step(ctx, p)}\n"
        f"Keep it under {p.word_budget} words."
    )


_HINT_LEVELS = {
    1: "Give a gentle nudge: point them to the relevant principle or idea and ask a guiding question. "
       "Do NOT name the formula to use and do NOT do any calculation.",
    2: "They are still stuck. Name the relevant law/formula, explain what each quantity means for "
       "this question, and show the first step only.",
    3: "They are very stuck. Walk through the reasoning step by step, but STOP before the final "
       "step and let them finish it.",
}


def _hint_task(ctx: TutoringContext, p: StudentProfile) -> str:
    level = max(1, min(ctx.hint_level, 3))
    extra = ""
    if p.weak_prereqs and level >= 2:
        extra = f"Briefly remind them of {p.weak_prereqs[0]} using the PREREQUISITE excerpt.\n"
    return (
        "TASK: The student is in the middle of a quiz and asked for a hint.\n"
        "NEVER state or imply which option is correct, and never give the final numerical answer.\n"
        + ("Everything in your hint must agree with the TEACHER'S SOLUTION (e.g. which quantities change "
           "and which stay constant) — a misleading hint is worse than none.\n" if ctx.solution else "") +
        f"Hint level {level} of 3: {_HINT_LEVELS[level]}\n"
        f"{extra}"
        f"Keep it under {p.word_budget} words."
    )


def _chat_task(ctx: TutoringContext, p: StudentProfile) -> str:
    refresher = (
        f"If their question depends on {', '.join(p.weak_prereqs)}, start with a 1–2 sentence "
        "refresher from the PREREQUISITE excerpts.\n" if p.weak_prereqs else ""
    )
    return (
        "TASK: Answer the student's question below, grounded in the excerpts with citations. "
        "If they say they're still confused, explain it a different way than before (new analogy or "
        "smaller steps) rather than repeating yourself.\n"
        f"{refresher}"
        + ("Do NOT write a check question — a practice question will be added after your reply.\n"
           if ctx.check_item is not None else
           f"End with {_CHECK_QUESTION[p.ability]} unless they only asked for a quick fact.\n") +
        f"Keep it under {p.word_budget} words."
    )


def build_messages(ctx: TutoringContext, profile: Optional[StudentProfile] = None) -> List[Dict[str, str]]:
    p = profile or build_profile(ctx)
    topic = ctx.concept_name + (f" (chapter: {ctx.chapter_name})" if ctx.chapter_name else "")

    sections = [f"TOPIC: {topic}"]
    if ctx.question_text:
        sections.append(f"QUIZ QUESTION:\n{ctx.question_text}")
        if ctx.options:
            sections.append(f"OPTIONS:\n{_options_block(ctx)}")
    if ctx.mode == "feedback":
        sections.append(f"STUDENT'S ANSWER: {_answer_text(ctx, ctx.student_answer)}")
        sections.append(f"CORRECT ANSWER: {_answer_text(ctx, ctx.correct_answer)}")

    if ctx.solution and ctx.mode == "feedback":
        sections.append("TEACHER'S SOLUTION (correct — build your explanation on this reasoning):\n"
                        + ctx.solution)
    elif ctx.solution and ctx.mode == "hint":
        sections.append("TEACHER'S SOLUTION (PRIVATE — use it only to aim your hint; never reveal the "
                        "answer, the correct option, or the final value):\n" + ctx.solution)

    sections.append("EXCERPTS:\n" + _format_excerpts(ctx.retrieved_chunks, ctx.prerequisite_chunks))
    note = _excerpt_quality_note(ctx)
    if note:
        sections.append(note)
    sections.append(_profile_block(ctx, p))

    task = {"feedback": _feedback_task, "hint": _hint_task, "chat": _chat_task}[ctx.mode](ctx, p)
    if needs_working(ctx):
        task = (
            "BEFORE replying, solve the quiz question yourself step by step inside <working></working> "
            "tags (the student never sees this). Check that your working reaches the CORRECT ANSWER "
            "given above; if it doesn't, find your mistake before writing the reply.\n" + task
            if ctx.mode == "feedback" else
            "BEFORE replying, solve the quiz question yourself step by step inside <working></working> "
            "tags (the student never sees this), so that your hint points the right way.\n" + task
        )
    sections.append(task)
    if ctx.mode == "chat":
        sections.append(f"STUDENT'S QUESTION:\n{ctx.user_query or ctx.question_text}")
    elif ctx.mode == "hint" and ctx.user_query:
        sections.append(f"STUDENT'S MESSAGE:\n{ctx.user_query}")

    messages = [{"role": "system", "content": SYSTEM_PROMPT}]
    if ctx.mode == "chat":
        for m in ctx.history:
            if m.role in ("user", "assistant") and m.content.strip():
                messages.append({"role": m.role, "content": m.content.strip()[:1500]})
    messages.append({"role": "user", "content": "\n\n".join(sections)})
    return messages


def needs_working(ctx: TutoringContext) -> bool:
    """Private chain-of-thought when there's a question but no teacher solution."""
    return bool(ctx.question_text) and not ctx.solution and ctx.mode in ("feedback", "hint")


# ══════════════════════════════════════════════════════════════════════════════
# LLM call, post-processing, fallback
# ══════════════════════════════════════════════════════════════════════════════

class LLMUnavailable(RuntimeError):
    pass


def _call_ollama(messages: List[Dict[str, str]], word_budget: int, extra_tokens: int = 0) -> str:
    if not OLLAMA_HOST:
        raise LLMUnavailable("OLLAMA_HOST not configured")
    payload = {
        "model": OLLAMA_MODEL,
        "messages": messages,
        "stream": False,
        "options": {
            "temperature": OLLAMA_TEMPERATURE,
            "top_p": 0.9,
            "num_ctx": OLLAMA_NUM_CTX,
            # ~1.6 tokens per word plus headroom for markdown; cut-offs are trimmed below.
            "num_predict": int(word_budget * 2.0) + 60 + extra_tokens,
        },
    }
    try:
        r = requests.post(f"{OLLAMA_HOST}/api/chat", json=payload, timeout=OLLAMA_TIMEOUT_S)
        r.raise_for_status()
        data = r.json()
    except Exception as e:  # network error, timeout, bad JSON
        raise LLMUnavailable(str(e)) from e
    text = (data.get("message") or {}).get("content", "").strip()
    if not text:
        raise LLMUnavailable("empty response")
    if data.get("done_reason") == "length":
        text = _trim_to_last_sentence(text)
    return text


def _trim_to_last_sentence(text: str) -> str:
    cut = max(text.rfind(". "), text.rfind(".\n"), text.rfind("?"), text.rfind("!"))
    return text[: cut + 1].rstrip() if cut > len(text) * 0.5 else text


def _strip_working(text: str) -> str:
    if "</working>" in text:
        return text.split("</working>", 1)[1]
    if "<working>" in text:          # unterminated: drop everything from the tag
        return text.split("<working>", 1)[0]
    return text


def _clean_output(text: str) -> str:
    text = _strip_working(text)
    # Strip LaTeX delimiters / headings the model sometimes emits despite instructions.
    text = re.sub(r"\$\$?(.+?)\$\$?", r"\1", text, flags=re.S)
    text = re.sub(r"\\(?:times)", "×", text)
    text = re.sub(r"\\(?:frac)\{([^}]*)\}\{([^}]*)\}", r"(\1)/(\2)", text)
    text = re.sub(r"^#{1,6}\s*", "", text, flags=re.M)
    # Internal prompt labels must not reach the student.
    text = re.sub(r"[^.!?\n]*teacher'?s solution[^.!?\n]*[.!?]?", "", text, flags=re.I)
    text = re.sub(r"\[(?:teacher'?s solution|working)\]", "", text, flags=re.I)
    text = re.sub(r"\n{3,}", "\n\n", text)
    return text.strip()


def _reveals_answer(text: str, ctx: TutoringContext) -> bool:
    """Hint-mode guard: did the model give away the correct option?"""
    if not ctx.correct_answer or ctx.correct_answer == "N/A":
        return False
    key = ctx.correct_answer.strip().upper()
    low = text.lower()
    patterns = [rf"\b(?:answer|option)\s*(?:is|=|:)?\s*\(?{key.lower()}\)?\b",
                rf"\bcorrect (?:answer|option) is\b"]
    if any(re.search(pt, low) for pt in patterns):
        return True
    opt = ctx.options.get(key, "") if ctx.options else ""
    return bool(opt) and len(opt) > 3 and opt.lower() in low and "correct" in low


def _fallback(ctx: TutoringContext, p: StudentProfile) -> str:
    """Deterministic, still-useful answer when the LLM is unavailable."""
    best = ctx.retrieved_chunks[0].chunk if ctx.retrieved_chunks else None
    excerpt = ""
    if best:
        sents = re.split(r"(?<=[.!?])\s+", best.text)
        excerpt = " ".join(sents[:3 if p.ability != "advanced" else 2])
    cite = f" *({best.citation()})*" if best else ""
    lines = []
    if ctx.mode == "feedback":
        correct = _answer_text(ctx, ctx.correct_answer)
        if ctx.is_correct:
            lines.append(f"✅ Correct — **{correct}**.")
        else:
            lines.append(f"Not quite — the correct answer is **{correct}**.")
        if ctx.solution:
            lines.append(f"**Why:** {ctx.solution}")
    elif ctx.mode == "hint":
        lines.append(f"**Hint:** think about the key idea of *{ctx.concept_name}*.")
    if p.weak_prereqs:
        lines.append(f"It may help to revise **{', '.join(p.weak_prereqs)}** first.")
    if excerpt and not (ctx.mode == "feedback" and ctx.solution):
        lines.append(f"From your study material: {excerpt}{cite}")
    elif not excerpt and not ctx.solution:
        lines.append(f"Review the study material on **{ctx.concept_name}**.")
    lines.append("_(The AI tutor is offline right now, so this is a shorter answer.)_")
    return "\n\n".join(lines)


def format_check_item(item) -> str:
    opts = "\n".join(f"- **{k})** {v}" for k, v in sorted(item.options.items()))
    return f"**Check yourself:** {item.question_text}\n\n{opts}"


def check_item_payload(item) -> Optional[Dict[str, object]]:
    if item is None:
        return None
    # Never include the answer here; the portal can check it server-side by id.
    return {"question_id": item.question_id, "question_text": item.question_text,
            "options": dict(item.options), "topic": item.topic, "difficulty": item.difficulty}


# Two-level cache. Text depends on the student's *situation*, not identity, so
# one generation serves every student in that situation:
#   L1 — in-process LRU (fast path),
#   L2 — tutor_store SQLite (persistent, shared across workers, pre-generatable).
# The check item is chosen per student (from their exact theta) and appended
# after the lookup, so it is not part of the key — only whether one exists is,
# because that changes the prompt's last step.
_CACHE: "OrderedDict[str, str]" = OrderedDict()
_CACHE_MAX = 1024


def cache_key(ctx: TutoringContext, p: StudentProfile) -> Optional[str]:
    if ctx.mode == "chat":
        return None
    blob = json.dumps([
        PROMPT_VERSION, OLLAMA_MODEL,
        ctx.mode, ctx.question_text, ctx.student_answer, ctx.correct_answer, ctx.is_correct,
        ctx.misconception_tag, ctx.hint_level if ctx.mode == "hint" else 0, ctx.user_query,
        p.ability, p.mastery, sorted(p.weak_prereqs), sorted(p.unassessed_prereqs),
        [rc.chunk.chunk_id for rc in ctx.retrieved_chunks + ctx.prerequisite_chunks],
        ctx.solution, difficulty_signal(ctx), ctx.check_item is not None,
        ctx.approach, sorted(ctx.failed_approaches),
    ], sort_keys=True)
    return hashlib.sha1(blob.encode()).hexdigest()


_cache_key = cache_key  # backwards-compatible name


def _cache_lookup(key: str) -> Optional[str]:
    if key in _CACHE:
        _CACHE.move_to_end(key)
        return _CACHE[key]
    text = tutor_store.cache_get(key)
    if text:
        _remember(key, text)
    return text


def _remember(key: str, text: str) -> None:
    _CACHE[key] = text
    if len(_CACHE) > _CACHE_MAX:
        _CACHE.popitem(last=False)


def sources_for(ctx: TutoringContext) -> List[Dict[str, str]]:
    out = []
    for i, rc in enumerate(list(ctx.retrieved_chunks) + list(ctx.prerequisite_chunks), 1):
        c = rc.chunk
        out.append({
            "ref": f"[{i}]",
            "title": c.source + (f" — {c.section}" if c.section and c.section != c.topic else ""),
            "excerpt": c.text[:400] + ("…" if len(c.text) > 400 else ""),
            "page": f"p. {c.page}" if c.page else (c.section or ""),
        })
    return out


def generate_tutoring_response(context: TutoringContext,
                               profile: Optional[StudentProfile] = None) -> TutoringResponse:
    """Generate a personalised, grounded tutoring response."""
    profile = profile or build_profile(context)
    chunk_ids = [rc.chunk.chunk_id for rc in context.retrieved_chunks + context.prerequisite_chunks]
    key = cache_key(context, profile)
    text = _cache_lookup(key) if key else None
    cached = text is not None
    used_llm = True

    if not cached:
        messages = build_messages(context, profile)
        extra = 450 if needs_working(context) else 0
        try:
            text = _clean_output(_call_ollama(messages, profile.word_budget, extra))
            if not text:
                raise LLMUnavailable("reply was empty after removing working")
            if context.mode == "hint" and _reveals_answer(text, context):
                messages[-1]["content"] += (
                    "\n\nIMPORTANT: Your previous draft revealed the answer. Rewrite the hint so it does "
                    "NOT reveal or hint at which option is correct."
                )
                text = _clean_output(_call_ollama(messages, profile.word_budget, extra))
                if not text or _reveals_answer(text, context):
                    raise LLMUnavailable("hint kept revealing the answer")
        except LLMUnavailable as e:
            print(f"WARNING: LLM unavailable, using fallback: {e}")
            text = _fallback(context, profile)
            used_llm = False

        if key and used_llm:      # never cache the offline fallback
            _remember(key, text)
            meta = context.cache_meta
            tutor_store.cache_put(key, text, {
                "mode": context.mode,
                "question_id": meta.get("question_id"),
                "question_text": context.question_text[:500],
                "student_answer": context.student_answer,
                "is_correct": None if context.is_correct is None else int(context.is_correct),
                "hint_level": context.hint_level if context.mode == "hint" else None,
                "topic": meta.get("topic") or context.concept_name,
                "ability": profile.ability,
                "mastery": profile.mastery,
                "approach": context.approach,
                "model": OLLAMA_MODEL,
                "origin": meta.get("origin", "live"),
            })

    if context.check_item is not None:
        text = f"{text}\n\n{format_check_item(context.check_item)}"

    return TutoringResponse(
        response_text=text,
        retrieved_chunk_ids=chunk_ids,
        turn_number=context.turn_number,
        sources=sources_for(context),
        profile=profile.as_dict(),
        used_llm=used_llm,
        check_item=check_item_payload(context.check_item),
        approach=context.approach,
        cached=cached,
    )
