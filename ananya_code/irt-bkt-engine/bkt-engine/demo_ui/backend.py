import sys
import os
from pathlib import Path

# ─── Robust path resolution for Windows ────────────────────────────────────────
# demo_ui/backend.py is at:
#   .../ananya_code/irt-bkt-engine/bkt-engine/demo_ui/backend.py
#
# We need to add:
#   bkt-engine/          → for "from examples.mock_orchestrator import ..."
#   irt-engine/          → for "from irt.theta import ..."
#   rag-implementation/  → for "from integration.orchestrator import ..."

_this_file   = Path(__file__).resolve()
_demo_ui     = _this_file.parent           # bkt-engine/demo_ui/
_bkt_engine  = _demo_ui.parent            # bkt-engine/
_irt_bkt_root= _bkt_engine.parent         # irt-bkt-engine/
_irt_engine  = _irt_bkt_root / "irt-engine"
_rag_impl    = _irt_bkt_root / "rag-implementation"

for _p in [str(_irt_bkt_root), str(_bkt_engine), str(_irt_engine), str(_rag_impl)]:
    if _p not in sys.path:
        sys.path.insert(0, _p)

import json

from fastapi import FastAPI, HTTPException
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel
from typing import List, Dict, Any, Optional

from examples.mock_orchestrator import BKTOrchestrator, IRTItemBank, IRTStudentProfile, ConceptIRTInfo, PracticeQuestion
from irt.theta import estimate_theta, AnswerRecord, QuestionIRTParameters
from irt.mastery_initializer import initialize_mastery, ConceptAttempt
from irt.bloom_mapper import difficulty_for

from integration.orchestrator import RAGOrchestrator
from data.seed_questions import get_tagged_questions
from adaptive_service import AnswerInput, load_default_evaluator
from adaptive_service.evaluator import portal_items_from_sqlite

app = FastAPI(title="BKT & IRT Interactive Quiz Engine")

app.mount("/static", StaticFiles(directory=str(_demo_ui / "static")), name="static")

# Load questions from JSON
QUESTIONS_FILE = _demo_ui / "questions.json"
try:
    with open(QUESTIONS_FILE, "r") as f:
        questions_data = json.load(f)
except Exception as e:
    print(f"Error loading {QUESTIONS_FILE}: {e}")
    questions_data = []

# Load concepts for name lookup
CONCEPTS_FILE = _demo_ui / "concepts.json"
concept_name_map = {}  # concept_id -> concept_name
try:
    with open(CONCEPTS_FILE, "r") as f:
        concepts_data = json.load(f)
    for c in concepts_data:
        concept_name_map[c["concept_id"]] = c["concept_name"]
except Exception as e:
    print(f"Error loading {CONCEPTS_FILE}: {e}")

# Also load Prisma Topic UUID -> Topic.name so RAG prompts get human-readable names
_prisma_db = _irt_bkt_root.parent.parent / "tanya_code" / "capstone-quiz-portal" / "backend" / "prisma" / "dev.db"
if _prisma_db.exists():
    try:
        import sqlite3
        _conn = sqlite3.connect(str(_prisma_db))
        for _tid, _tname in _conn.execute("SELECT id, name FROM Topic"):
            concept_name_map[_tid] = _tname
        _conn.close()
    except Exception as _e:
        print(f"Warning: could not load Topic names from dev.db: {_e}")

# Update questions with misconception tags
try:
    tagged_questions = get_tagged_questions()
    if tagged_questions:
        questions_data = tagged_questions
except Exception as e:
    print(f"Error loading tagged questions: {e}")

# Build item bank
items = {}
for q in questions_data:
    try:
        b = difficulty_for(q.get("bloom", "understand"))
    except:
        b = 0.0  # fallback
    items[q["id"]] = (1.0, b)  # default discrimination a=1.0

item_bank = IRTItemBank(items=items)
# Portal questions with their IRT parameters (dev.db): per-topic mastery cuts
# and the overall cut come from the questions students actually take.
# Restart the backend after re-importing questions.
_portal_items = portal_items_from_sqlite(_prisma_db)
print(f"Adaptive evaluator: {len(_portal_items)} portal items with IRT parameters from {_prisma_db.name}")
adaptive_evaluator = load_default_evaluator(
    extra_items={qid: (a, b, 0.25) for qid, (a, b) in items.items()},
    portal_items=_portal_items,
)

@app.get("/api/quiz")
def get_quiz():
    return questions_data

class AnswerSubmit(BaseModel):
    question_id: str
    is_correct: bool
    response_time_ms: int
    selected_option: str = ""  # The option key the student selected (e.g., "A", "B")

class QuizSubmitRequest(BaseModel):
    student_id: str = "student_live"
    diagnostic_answers: List[AnswerSubmit]
    practice_answers: List[AnswerSubmit]

@app.post("/api/quiz/submit")
def submit_quiz(req: QuizSubmitRequest):
    if not req.diagnostic_answers:
        raise HTTPException(status_code=400, detail="No diagnostic answers provided")
        
    # 1. Prepare IRT parameters and records for Theta estimation
    irt_params = []
    for a_record in req.diagnostic_answers:
        a, b = item_bank.get(a_record.question_id)
        irt_params.append(QuestionIRTParameters(
            question_id=a_record.question_id,
            discrimination=a,
            difficulty=b
        ))
        
    responses = [AnswerRecord(a.question_id, a.is_correct) for a in req.diagnostic_answers]
    
    # 2. Estimate Theta
    theta_result = estimate_theta(responses, irt_params)
    
    # 3. Initialize Mastery for all concepts seen in diagnostic
    concept_attempts = []
    q_dict = {q["id"]: q for q in questions_data}
    
    for a in req.diagnostic_answers:
        q_info = q_dict.get(a.question_id)
        if not q_info:
            continue
        concept_attempts.append(ConceptAttempt(
            concept_id=q_info["concept_id"],
            question_id=a.question_id,
            is_correct=a.is_correct,
            bloom_level=q_info.get("bloom", "understand")
        ))
        
    mastery_res = initialize_mastery(req.student_id, theta_result, concept_attempts)
    
    # 4. Prepare BKT Orchestrator Inputs
    student_profile = IRTStudentProfile(
        student_id=req.student_id,
        theta=theta_result.theta,
        theta_se=theta_result.standard_error or 0.5,
        converged=theta_result.converged
    )
    
    concept_info = {}
    for cid, mastery in mastery_res.concept_masteries.items():
        b_vals = []
        for a in req.diagnostic_answers:
            if q_dict[a.question_id]["concept_id"] == cid:
                b_vals.append(item_bank.get(a.question_id)[1])
                
        concept_info[cid] = ConceptIRTInfo(
            concept_id=cid,
            item_difficulties=b_vals,
            n_attempted_diagnostic=mastery.n_attempted,
            n_correct_diagnostic=mastery.n_correct
        )
        
    # 5. Run BKT Orchestrator on practice answers
    bkt_orchestrator = BKTOrchestrator(
        student=student_profile,
        item_bank=item_bank,
        concept_info=concept_info
    )
    
    # Wrap in RAGOrchestrator
    orchestrator = RAGOrchestrator(
        bkt_orchestrator=bkt_orchestrator,
        session_id=req.student_id,
        concept_name_map=concept_name_map
    )
    
    initial_p_l0 = {cid: state.p_l for cid, state in bkt_orchestrator.states.items()}
    history = []
    tutoring_interventions = []
    
    for i, p_ans in enumerate(req.practice_answers, 1):
        q_info = q_dict.get(p_ans.question_id)
        if not q_info:
            continue
        
        pq = PracticeQuestion(
            question_id=p_ans.question_id,
            concept_id=q_info["concept_id"],
            response_time_ms=p_ans.response_time_ms,
            is_correct=p_ans.is_correct
        )
        
        correct_answer = q_info.get("correct_answer", "")
        misconception_tag = None
        if not p_ans.is_correct and "misconception_tags" in q_info:
            tags_map = q_info["misconception_tags"]
            if p_ans.selected_option and p_ans.selected_option in tags_map:
                misconception_tag = tags_map[p_ans.selected_option]
            elif tags_map:
                misconception_tag = next(iter(tags_map.values()))
        
        try:
            result = orchestrator.process_answer(pq, correct_answer=correct_answer, misconception_tag=misconception_tag)
        except Exception as e:
            print(f"RAG processing error for {pq.question_id}: {e}")
            bkt_result = bkt_orchestrator.process_answer(pq)
            from dataclasses import dataclass as _dc
            @_dc
            class _FallbackResult:
                bkt_result: object
                tutoring_turn: object = None
            result = _FallbackResult(bkt_result=bkt_result)
        
        history.append({
            "step": i,
            "question_id": pq.question_id,
            "concept_id": pq.concept_id,
            "concept_name": concept_name_map.get(pq.concept_id, pq.concept_id),
            "is_correct": pq.is_correct,
            "p_l": result.bkt_result.new_state.p_l,
            "message": "Update processed"
        })
        
        if result.tutoring_turn:
            tutoring_interventions.append({
                "concept_id": result.tutoring_turn.concept_id,
                "concept_name": concept_name_map.get(result.tutoring_turn.concept_id, result.tutoring_turn.concept_id),
                "student_answer": result.tutoring_turn.student_answer,
                "tutor_response": result.tutoring_turn.tutor_response,
                "turn_number": result.tutoring_turn.turn_number,
                "misconception_tag": result.tutoring_turn.misconception_tag,
                "mastery_at_turn": result.tutoring_turn.mastery_at_turn
            })
            
    summary = bkt_orchestrator.mastery_summary()
    
    # Run Prerequisite Tracing for Concepts < 0.6
    from bkt.graph_tracker import KnowledgeGraph
    try:
        kg = KnowledgeGraph(str(_demo_ui / "edges.json"))
        tracing_results = {}
        mastery_dict = {cid: stats["p_l"] for cid, stats in summary.items()}
        
        for cid, stats in summary.items():
            if stats["p_l"] < 0.60:
                failing_prereqs = kg.find_failing_prerequisites(cid, mastery_dict, threshold=0.6)
                if failing_prereqs:
                    tracing_results[cid] = failing_prereqs
    except Exception as e:
        print(f"Graph tracing error: {e}")
        tracing_results = {}
    
    # Build suggestions based on final mastery
    suggestions = []
    for cid, stats in summary.items():
        cname = concept_name_map.get(cid, cid)
        score = stats["p_l"]
        if score > 0.90:
            suggestions.append(f"{cname} ({cid}): Mastery achieved! Great job.")
        elif score < 0.60:
            trace = tracing_results.get(cid)
            if trace:
                prereq_names = [f"{concept_name_map.get(t['concept_id'], t['concept_id'])}" for t in trace]
                suggestions.append(f"{cname} ({cid}): Needs review. Failing prerequisites: {', '.join(prereq_names)}. We suggest reviewing them first.")
            else:
                suggestions.append(f"{cname} ({cid}): Needs review. AI Tutor remediation recommended.")
        else:
            suggestions.append(f"{cname} ({cid}): On track, keep practicing.")
            
    if not suggestions:
        suggestions = ["Not enough data for concepts. Try answering more questions!"]

    return {
        "theta": theta_result.theta,
        "initial_masteries": initial_p_l0,
        "history": history,
        "summary": summary,
        "suggestions": suggestions,
        "tracing_results": tracing_results,
        "tutoring_interventions": tutoring_interventions,
        "concept_names": concept_name_map
    }



class AdaptiveAnswerSubmit(BaseModel):
    question_id: str
    topic_id: str
    is_correct: bool
    time_spent: int = 0
    answer_changes: int = 0
    selected_option: str = ""
    irt_a: Optional[float] = None
    irt_b: Optional[float] = None
    irt_c: Optional[float] = None

class QuizEvaluationRequest(BaseModel):
    user_id: str
    current_theta: float = 0.0
    current_theta_se: float = 1.0
    answers: List[AdaptiveAnswerSubmit]

class PrerequisiteIn(BaseModel):
    name: str
    mastery: Optional[float] = None   # 0–1; None = never assessed


class ChatTurnIn(BaseModel):
    role: str        # "user" | "assistant"
    content: str


class TopicAttemptIn(BaseModel):
    attempt_id: str
    at: float                  # epoch seconds the attempt was submitted
    correct: int
    total: int


class GroundedExplainRequest(BaseModel):
    """Hint (mid-quiz) or chat request for the RAG tutor."""
    user_id: str
    topic_id: str = ""
    topic_name: str = ""
    chapter_name: str = ""
    question_id: str = ""             # question-bank id when known (exact match)
    question_text: str = ""
    options: Dict[str, str] = {}
    correct_answer: str = ""          # used privately to keep hints accurate; never revealed
    user_query: str = ""
    mode: str = "chat"                # "chat" | "hint"
    hint_level: int = 1
    current_theta: float = 0.0
    theta_se: Optional[float] = None
    mastery_probability: float = 0.5
    prerequisites: List[PrerequisiteIn] = []
    prerequisite_gaps: List[str] = []  # legacy: names only
    history: List[ChatTurnIn] = []


class EvaluateAnswerRequest(BaseModel):
    """Post-answer feedback request for the RAG tutor."""
    user_id: str
    question_text: str
    selected_answer: str
    correct_answer: str
    is_correct: bool
    current_theta: float
    mastery_probability: float
    topic_id: str = "generic"
    topic_name: str = ""
    chapter_name: str = ""
    options: Dict[str, str] = {}
    question_id: str = ""
    theta_se: Optional[float] = None
    misconception_tag: Optional[str] = None
    prerequisites: List[PrerequisiteIn] = []
    prerequisite_gaps: List[str] = []  # legacy: names only
    # Approach history: which attempt this answer belongs to, when it was
    # answered, and the student's past attempts on this topic.
    attempt_id: str = ""
    attempt_at: Optional[float] = None
    topic_history: List[TopicAttemptIn] = []

@app.post("/api/v1/adaptive/evaluate")
def api_adaptive_evaluate(req: QuizEvaluationRequest):
    """
    Called by the Node.js backend after each quiz or attempt submission.
    Runs 3PL EAP theta estimation (centered on current_theta) and
    per-domain IRT mastery P(theta >= cut_score | responses).
    """
    answers = [
        AnswerInput(
            question_id=ans.question_id,
            topic_id=ans.topic_id,
            is_correct=ans.is_correct,
            time_spent=ans.time_spent,
            answer_changes=ans.answer_changes,
            irt_a=ans.irt_a,
            irt_b=ans.irt_b,
            irt_c=ans.irt_c,
        )
        for ans in req.answers
    ]
    return adaptive_evaluator.evaluate(
        user_id=req.user_id,
        current_theta=req.current_theta,
        answers=answers,
        current_theta_se=req.current_theta_se,
    ).to_dict()

# ── Computerised adaptive testing: next question after each answer ───────────
from adaptive_service.cat import CatConfig, CatItem, expected_score, next_step as cat_next_step


class CatItemIn(BaseModel):
    question_id: str
    irt_a: float
    irt_b: float
    irt_c: Optional[float] = None


class CatAnsweredIn(CatItemIn):
    is_correct: bool


class CatNextRequest(BaseModel):
    current_theta: float = 0.0
    current_theta_se: float = 1.0
    answered: List[CatAnsweredIn] = []     # this attempt, in the order they were asked
    pool: List[CatItemIn]                  # every question the quiz may use
    history: List[CatAnsweredIn] = []      # earlier answers on this topic (other attempts) → starting point
    seen_before: List[str] = []            # question ids answered in earlier attempts → avoided
    min_items: int = 6
    max_items: int = 12
    se_target: float = 0.40
    randomesque: int = 3


def _cat_item(x: CatItemIn) -> CatItem:
    return CatItem(x.question_id, x.irt_a, x.irt_b, x.irt_c if x.irt_c is not None else 0.25)


@app.post("/api/v1/adaptive/next-item")
def api_adaptive_next_item(req: CatNextRequest):
    """
    Called by the Node backend after each answer in an adaptive quiz. Returns
    the running EAP ability estimate and the next question to ask (or done).
    `expected_score` is the IRT true score on the whole pool at that estimate,
    which the portal stores as the attempt's score so adaptive and fixed
    attempts stay comparable.
    """
    pool = [_cat_item(x) for x in req.pool]
    answered = [(_cat_item(x), x.is_correct) for x in req.answered]
    cfg = CatConfig(min_items=max(1, req.min_items), max_items=max(1, req.max_items),
                    se_target=req.se_target, randomesque=max(1, req.randomesque))
    history = [(_cat_item(x), x.is_correct) for x in req.history]
    step = cat_next_step(answered, pool, req.current_theta, req.current_theta_se, cfg,
                         history=history, seen_before=req.seen_before)
    return {
        "theta": step.theta,
        "theta_se": step.theta_se,
        "next_question_id": step.next_question_id,
        "done": step.done,
        "reason": step.reason,
        "n_answered": step.n_answered,
        "information": step.information,
        "expected_score": round(expected_score(step.theta, pool), 3),
        "start_theta": step.start_theta,
        "start_source": step.start_source,
        "history_used": step.history_used,
        "pool_size": len(pool),
    }


# ── BKT topic mastery: per-student, per-topic P(known) for the portal ────────
from adaptive_service.bkt_mastery import BktObservation, BktPrior, update_topic_mastery


class BktObservationIn(BaseModel):
    question_id: str
    is_correct: bool
    irt_a: Optional[float] = None
    irt_b: Optional[float] = None
    irt_c: Optional[float] = None
    time_spent: Optional[float] = None  # seconds


class BktPriorIn(BaseModel):
    p_known: float
    attempt_count: int = 0
    correct_count: int = 0


class BktUpdateRequest(BaseModel):
    user_id: str
    topic_id: str
    theta: float = 0.0               # ability BEFORE this attempt
    theta_se: Optional[float] = None
    prior: Optional[BktPriorIn] = None  # stored state; None → seed from IRT
    observations: List[BktObservationIn]  # this attempt's answers, in order


@app.post("/api/v1/mastery/bkt-update")
def api_bkt_update(req: BktUpdateRequest):
    """
    Called by the Node backend after each completed attempt. Runs BKT over the
    attempt's answers, starting from the stored P(known) for this student and
    topic (or an IRT-seeded prior the first time), with guess/slip/learn
    parameters derived from each item's IRT a/b/c at the student's theta.
    """
    result = update_topic_mastery(
        student_id=req.user_id,
        topic_id=req.topic_id,
        theta=req.theta,
        theta_se=req.theta_se,
        prior=BktPrior(**req.prior.model_dump()) if req.prior else None,
        observations=[
            BktObservation(
                question_id=o.question_id,
                is_correct=o.is_correct,
                irt_a=o.irt_a,
                irt_b=o.irt_b,
                irt_c=o.irt_c,
                time_spent_sec=o.time_spent,
            )
            for o in req.observations
        ],
    )
    return result.to_dict()


from rag.pipeline import tutor as rag_tutor, prerequisite_statuses
from rag.models import ChatMessage


def _topic_name(topic_id: str, topic_name: str) -> str:
    """Prefer the portal's topic name; fall back to legacy concept-id lookups."""
    if topic_name:
        return topic_name
    if topic_id and topic_id != "generic" and not (len(topic_id) == 36 and topic_id.count("-") == 4):
        return concept_name_map.get(topic_id, topic_id)
    return ""


def _stable_topic_id(topic_id: str) -> str:
    """Portal topic UUIDs are stable keys for approach history; 'generic' is not."""
    return topic_id if topic_id and topic_id != "generic" else ""


def _response_payload(resp) -> Dict[str, Any]:
    return {
        "sources": resp.sources,
        "profile": resp.profile,
        "check_item": resp.check_item,
        "used_llm": resp.used_llm,
        "approach": resp.approach,
        "cached": resp.cached,
    }


@app.post("/api/v1/tutor/grounded-explain")
def api_grounded_explain(req: GroundedExplainRequest):
    """
    Called by the Node.js backend for hints (mode="hint") and tutor chat
    (mode="chat"). Personalised by theta, concept mastery and prerequisite
    gaps; grounded in course material + NCERT with citations.
    """
    mode = req.mode if req.mode in ("hint", "chat") else "chat"
    try:
        resp = rag_tutor(
            mode=mode,
            topic_name=_topic_name(req.topic_id, req.topic_name),
            chapter_name=req.chapter_name,
            question_id=req.question_id,
            question_text=req.question_text,
            options=req.options,
            correct_answer=req.correct_answer,
            user_query=req.user_query or ("" if mode == "hint" else req.question_text),
            hint_level=req.hint_level,
            theta=req.current_theta,
            theta_se=req.theta_se,
            mastery_probability=req.mastery_probability,
            prerequisites=prerequisite_statuses([p.dict() for p in req.prerequisites]),
            prerequisite_gaps=req.prerequisite_gaps,
            history=[ChatMessage(h.role, h.content) for h in req.history],
            student_id=req.user_id,
            topic_id=_stable_topic_id(req.topic_id),
        )
        return {"hint": resp.response_text, **_response_payload(resp)}
    except Exception as e:
        print(f"RAG tutor error: {e}")
        return {
            "hint": "I couldn't reach the study material just now. Re-read the question and "
                    "identify which law or formula it is testing.",
            "sources": [],
        }


@app.post("/api/v1/tutor/evaluate-answer")
def api_evaluate_answer(req: EvaluateAnswerRequest):
    """
    Called by the Node.js backend for personalised feedback on one answered
    question (quiz review).
    """
    try:
        resp = rag_tutor(
            mode="feedback",
            topic_name=_topic_name(req.topic_id, req.topic_name),
            chapter_name=req.chapter_name,
            question_id=req.question_id,
            question_text=req.question_text,
            options=req.options,
            student_answer=req.selected_answer,
            correct_answer=req.correct_answer,
            is_correct=req.is_correct,
            misconception_tag=req.misconception_tag,
            theta=req.current_theta,
            theta_se=req.theta_se,
            mastery_probability=req.mastery_probability,
            prerequisites=prerequisite_statuses([p.dict() for p in req.prerequisites]),
            prerequisite_gaps=req.prerequisite_gaps,
            student_id=req.user_id,
            attempt_id=req.attempt_id,
            event_at=req.attempt_at,
            topic_id=_stable_topic_id(req.topic_id),
            topic_history=[h.dict() for h in req.topic_history],
        )
        return {"evaluation": resp.response_text, **_response_payload(resp)}
    except Exception as e:
        print(f"RAG tutor error: {e}")
        correct = req.options.get(req.correct_answer, "") if req.options else ""
        label = f"{req.correct_answer}) {correct}" if correct else req.correct_answer
        evaluation = (f"Correct — **{label}**." if req.is_correct
                      else f"The correct answer is **{label}**. Review this topic and try a similar question.")
        return {"evaluation": evaluation, "sources": []}

from fastapi.responses import RedirectResponse

@app.get("/")
def read_root():
    return RedirectResponse(url="/static/index.html")
