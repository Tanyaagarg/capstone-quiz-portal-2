"""
pipeline.py — One entry point for all tutoring requests.

    question-bank lookup (teacher explanation, IRT difficulty)
    → retrieval: curated topic material + NCERT textbook passages
    → prerequisite refresher passages
    → personalised prompt → LLM → response with citations
    → calibrated "check yourself" item targeted at the student's theta
    → explanation approach chosen from this student's history on the topic
      (an approach that didn't help is not repeated; one that helped is reused)

Endpoints (FastAPI, CLI, orchestrator) should call `tutor()` rather than
wiring retrieval and generation themselves.
"""

import hashlib
import time
from typing import Any, Dict, List, Optional, Sequence

from . import question_bank, tutor_store
from .config import (
    CHECK_ITEM_OFFSET,
    MAX_PREREQS_IN_PROMPT,
    TOP_K_MATERIAL,
    TOP_K_TEXTBOOK,
)
from .models import ChatMessage, PrerequisiteStatus, RetrievedChunk, TutoringContext, TutoringResponse
from .tutor import build_profile, generate_tutoring_response
from .vector_store import resolve_chapters, resolve_course_topic, retrieve, search

MATERIAL_KINDS = ["material", "notes", "worked_example"]
TEXTBOOK_KINDS = ["text", "summary", "example", "activity"]


def _main_query(topic_name: str, question_text: str, user_query: str,
                options: Dict[str, str], correct_answer: str) -> str:
    parts = [topic_name]
    if user_query:
        parts.append(user_query)
    if question_text and question_text not in user_query:
        parts.append(question_text)
    # The correct option's text often carries the key term ("4R", "parallel").
    if options and correct_answer and correct_answer.upper() in options:
        parts.append(options[correct_answer.upper()])
    return " ".join(p for p in parts if p)[:1000]


def _is_uuid(s: str) -> bool:
    return len(s) == 36 and s.count("-") == 4


def _retrieve_main(query: str, course_topic: Optional[str], chapters: List[str],
                   concept_id: Optional[str]) -> List[RetrievedChunk]:
    """Curated material for the topic first, then NCERT passages for authority."""
    # Legacy BKT-demo concept IDs ("E13") still work.
    if concept_id and not _is_uuid(concept_id) and not chapters and not course_topic:
        hits = retrieve(concept_id, query, TOP_K_MATERIAL + TOP_K_TEXTBOOK)
        if hits:
            return hits

    material = search(query, chapters, TOP_K_MATERIAL, topic=course_topic,
                      kinds=MATERIAL_KINDS, max_distance=None if course_topic else 0.62)
    textbook = search(query, chapters, TOP_K_TEXTBOOK, kinds=TEXTBOOK_KINDS)
    hits = material + textbook
    if not hits and chapters:
        # Nothing close enough — relax once so the model sees the nearest
        # passages (the prompt tells it when excerpts are only loosely related).
        hits = search(query, chapters, TOP_K_MATERIAL + TOP_K_TEXTBOOK, max_distance=0.8)
    return hits


def _retrieve_prereqs(names: Sequence[str], fallback_chapters: List[str],
                      exclude: Sequence[str]) -> List[RetrievedChunk]:
    out: List[RetrievedChunk] = []
    seen = list(exclude)
    for name in names[:MAX_PREREQS_IN_PROMPT]:
        topic = resolve_course_topic(name)
        chapters = resolve_chapters(name) or fallback_chapters
        # Prefer the topic's key-points chunk — it is the most compact refresher.
        hits = search(f"{name} key points definition", chapters, 1, exclude_ids=seen,
                      topic=topic, kinds=["notes", "material"] if topic else None,
                      max_distance=None if topic else 0.62)
        for h in hits:
            out.append(h)
            seen.append(h.chunk.chunk_id)
    return out


def tutor(
    *,
    mode: str = "feedback",
    topic_name: str = "",
    chapter_name: str = "",
    concept_id: Optional[str] = None,
    question_id: str = "",
    question_text: str = "",
    options: Optional[Dict[str, str]] = None,
    student_answer: str = "",
    correct_answer: str = "",
    is_correct: Optional[bool] = None,
    misconception_tag: Optional[str] = None,
    solution: str = "",
    theta: float = 0.0,
    theta_se: Optional[float] = None,
    mastery_probability: float = 0.5,
    prerequisites: Optional[Sequence[PrerequisiteStatus]] = None,
    prerequisite_gaps: Optional[Sequence[str]] = None,
    user_query: str = "",
    hint_level: int = 1,
    history: Optional[Sequence[ChatMessage]] = None,
    turn_number: int = 1,
    include_check_item: bool = True,
    # ── approach history (all optional) ─────────────────────────────────────
    student_id: str = "",
    attempt_id: str = "",
    event_at: Optional[float] = None,        # epoch seconds the student answered
    topic_id: str = "",                      # stable topic key (portal UUID) if available
    topic_history: Optional[Sequence[Dict[str, Any]]] = None,  # [{attempt_id, at, correct, total}]
    approach: Optional[str] = None,          # force an approach (pre-generation, experiments)
    failed_approaches: Optional[Sequence[str]] = None,
    cache_origin: str = "live",
) -> TutoringResponse:
    if mode not in ("feedback", "hint", "chat"):
        raise ValueError(f"unknown mode {mode!r}")
    options = {k.strip().upper(): v for k, v in (options or {}).items() if v}

    # ── Question bank: ground truth + calibration for this item ─────────────
    bank_q = question_bank.find(question_text, question_id) if (question_text or question_id) else None
    if bank_q:
        options = options or dict(bank_q.options)
        correct_answer = correct_answer or bank_q.correct_answer
        solution = solution or bank_q.explanation
        question_text = question_text or bank_q.question_text
        if is_correct is None and student_answer:
            is_correct = student_answer.strip().upper() == bank_q.correct_answer

    # A bank question's own topic is canonical: the portal may name the same
    # topic differently, and a canonical topic keeps retrieval — and so the
    # shared cache key — identical for every portal and for pre-generation.
    if bank_q:
        course_topic = bank_q.topic
        topic_name, chapter_name = bank_q.topic, bank_q.chapter
    else:
        course_topic = resolve_course_topic(topic_name)
        topic_name = topic_name or concept_id or "Physics"
    chapters = ([bank_q.chapter] if bank_q else []) or resolve_chapters(topic_name, chapter_name)

    query = _main_query(topic_name, question_text, user_query, options, correct_answer)
    main = _retrieve_main(query, course_topic, chapters, concept_id)

    # Free chat with no topic (AI Tutor page): infer the course topic from the
    # best-matching curated material so the follow-up item can still be chosen.
    check_topic = course_topic
    if not check_topic and mode == "chat":
        check_topic = next((h.chunk.topic for h in main if h.chunk.topic), None)

    ctx = TutoringContext(
        concept_id=concept_id or topic_name,
        concept_name=topic_name,
        chapter_name=chapter_name,
        student_answer=student_answer,
        correct_answer=correct_answer,
        is_correct=is_correct,
        misconception_tag=misconception_tag,
        mastery_probability=mastery_probability,
        theta=theta,
        theta_se=theta_se,
        retrieved_chunks=main,
        turn_number=turn_number,
        prerequisite_gaps=list(prerequisite_gaps or []),
        prerequisites=list(prerequisites or []),
        mode=mode,
        question_text=question_text,
        options=options,
        user_query=user_query,
        hint_level=hint_level,
        history=list(history or []),
        solution=solution,
        item_difficulty=bank_q.b if bank_q else None,
    )

    profile = build_profile(ctx)
    ctx.cache_meta = {"question_id": bank_q.question_id if bank_q else (question_id or None),
                      "topic": course_topic or topic_name, "origin": cache_origin}
    record = _apply_approach(ctx, profile.ability, mode, is_correct, approach, failed_approaches,
                    student_id, attempt_id, event_at, topic_id or tutor_store.topic_key(course_topic or topic_name),
                    topic_history, bank_q.question_id if bank_q else question_id)

    # Refresher passages only for prerequisites the profile will actually use.
    wanted = profile.weak_prereqs or profile.unassessed_prereqs
    if wanted:
        ctx.prerequisite_chunks = _retrieve_prereqs(wanted, chapters, [c.chunk.chunk_id for c in main])

    # Calibrated follow-up item at the student's level (feedback + chat only;
    # a hint mid-quiz shouldn't hand out another question).
    if include_check_item and mode != "hint" and check_topic:
        if not (mode == "feedback" and is_correct and profile.mastery == "secure"):
            target_b = theta + CHECK_ITEM_OFFSET[profile.ability]
            ctx.check_item = question_bank.pick_check_item(
                check_topic, target_b,
                exclude_ids=[bank_q.question_id] if bank_q else [],
                exclude_text=question_text,
            )

    resp = generate_tutoring_response(ctx, profile)
    # Only count an approach as "given" if the student actually received it
    # (not the short offline fallback).
    if record and resp.used_llm:
        tutor_store.record_approach(*record)
    return resp


def _apply_approach(ctx: TutoringContext, ability: str, mode: str, is_correct: Optional[bool],
                    forced: Optional[str], forced_failed: Optional[Sequence[str]],
                    student_id: str, attempt_id: str, event_at: Optional[float], topic: str,
                    topic_history: Optional[Sequence[Dict[str, Any]]], question_id: str) -> Optional[tuple]:
    """
    Decide how to explain (wrong answers), and keep the student's record up to date.

    No student/attempt info → the first approach on the ability ladder, which is
    exactly what pre-generation covers, so those requests hit the shared cache.
    Returns the explanation-log entry to record once the reply is delivered.
    """
    if forced:
        if forced not in tutor_store.APPROACHES:
            raise ValueError(f"unknown approach {forced!r}")
        ctx.approach, ctx.failed_approaches = forced, list(forced_failed or [])
        return None

    tracked = bool(student_id and topic)
    if tracked and mode == "feedback" and is_correct is not None:
        when = event_at if event_at is not None else time.time()
        att = attempt_id or f"adhoc-{int(when)}"
        for h in topic_history or []:
            try:
                tutor_store.record_answer(student_id, topic, str(h["attempt_id"]), "__summary__",
                                          float(h["at"]), int(h["correct"]) >= int(h["total"]))
            except (KeyError, TypeError, ValueError):
                continue
        qkey = question_id or hashlib.sha1(ctx.question_text.encode()).hexdigest()[:16]
        tutor_store.record_answer(student_id, topic, att, qkey, when, bool(is_correct))
        if is_correct is False:
            plan = tutor_store.plan_approach(student_id, topic, att, when, ability)
            if plan and plan.approach:
                ctx.approach, ctx.failed_approaches = plan.approach, plan.failed[:3]
                return (student_id, topic, att, when, plan.approach)
    elif tracked and mode == "chat":
        ctx.approach = tutor_store.preferred_approach(student_id, topic)
        return None

    if mode == "feedback" and is_correct is False:
        ctx.approach = tutor_store.APPROACH_LADDER[ability][0]
    return None


def prerequisite_statuses(raw: Optional[Sequence]) -> List[PrerequisiteStatus]:
    """Accept [{"name":..., "mastery":...}] dicts (or plain names) from API payloads."""
    out = []
    for item in raw or []:
        if isinstance(item, str):
            out.append(PrerequisiteStatus(item, None))
        elif isinstance(item, dict) and item.get("name"):
            m = item.get("mastery")
            out.append(PrerequisiteStatus(item["name"], float(m) if m is not None else None))
        elif hasattr(item, "name"):
            out.append(PrerequisiteStatus(item.name, getattr(item, "mastery", None)))
    return out


__all__ = ["tutor", "prerequisite_statuses"]
