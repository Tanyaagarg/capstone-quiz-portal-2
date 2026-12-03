"""
question_bank.py — Calibrated question bank (dataset/results/calibrated_questions.csv).

Used by the tutor for three things:
  1. the teacher's worked explanation for a question (ground truth, so the LLM
     explains a known-correct solution instead of re-deriving it);
  2. the item's IRT difficulty b, compared with the student's theta, to tell a
     "this was hard for you" miss from a likely slip;
  3. picking a real, calibrated "check yourself" follow-up item from the same
     topic at a difficulty targeted to the student's ability.
"""

import csv
import difflib
import os
import re
from dataclasses import dataclass
from functools import lru_cache
from typing import Dict, List, Optional, Sequence

from .config import QUESTION_BANK_CSV


@dataclass(frozen=True)
class BankQuestion:
    question_id: str
    chapter: str
    topic: str
    bloom_level: str
    difficulty: str
    question_text: str
    options: Dict[str, str]
    correct_answer: str
    a: float
    b: float
    c: float
    explanation: str


def _norm(text: str) -> str:
    text = text.lower().replace("×", "x").replace("−", "-")
    return re.sub(r"[^a-z0-9]+", " ", text).strip()


@lru_cache(maxsize=1)
def _load(path: str = QUESTION_BANK_CSV) -> List[BankQuestion]:
    if not os.path.exists(path):
        print(f"WARNING: question bank not found at {path}; tutor will run without it")
        return []
    out = []
    with open(path, newline="", encoding="utf-8") as f:
        for r in csv.DictReader(f):
            try:
                out.append(BankQuestion(
                    question_id=r["question_id"].strip(),
                    chapter=r["chapter"].strip(),
                    topic=r["topic"].strip(),
                    bloom_level=r.get("bloom_level", "").strip(),
                    difficulty=r.get("difficulty", "").strip(),
                    question_text=r["question_text"].strip(),
                    options={k: r[f"option_{k.lower()}"].strip() for k in "ABCD"},
                    correct_answer=r["correct_answer"].strip().upper(),
                    a=float(r["irt_a"]), b=float(r["irt_b"]), c=float(r["irt_c"]),
                    explanation=r.get("explanation", "").strip(),
                ))
            except (KeyError, ValueError) as e:
                print(f"WARNING: skipping malformed question row {r.get('question_id')}: {e}")
    return out


@lru_cache(maxsize=1)
def _indexes():
    qs = _load()
    by_id = {q.question_id: q for q in qs}
    by_text = {_norm(q.question_text): q for q in qs}
    by_topic: Dict[str, List[BankQuestion]] = {}
    for q in qs:
        by_topic.setdefault(q.topic.lower(), []).append(q)
    return by_id, by_text, by_topic


def all_questions() -> List[BankQuestion]:
    return list(_load())


def topics() -> Dict[str, str]:
    """topic name -> chapter name."""
    return {q.topic: q.chapter for q in _load()}


def find(question_text: str = "", question_id: str = "") -> Optional[BankQuestion]:
    """Find a bank question by id, exact (normalised) text, or close fuzzy text match."""
    by_id, by_text, _ = _indexes()
    if question_id and question_id in by_id:
        return by_id[question_id]
    if not question_text:
        return None
    key = _norm(question_text)
    if key in by_text:
        return by_text[key]
    match = difflib.get_close_matches(key, list(by_text), n=1, cutoff=0.88)
    return by_text[match[0]] if match else None


def questions_for_topic(topic: str) -> List[BankQuestion]:
    return list(_indexes()[2].get(topic.lower(), []))


def pick_check_item(
    topic: str,
    target_b: float,
    exclude_ids: Sequence[str] = (),
    exclude_text: str = "",
) -> Optional[BankQuestion]:
    """The topic item whose difficulty b is closest to target_b (excluding the current one)."""
    pool = [
        q for q in questions_for_topic(topic)
        if q.question_id not in exclude_ids and _norm(q.question_text) != _norm(exclude_text)
    ]
    if not pool:
        return None
    # Prefer more discriminating items when difficulty ties.
    return min(pool, key=lambda q: (round(abs(q.b - target_b), 1), -q.a))


def p_correct(q: BankQuestion, theta: float) -> float:
    """3PL probability of a correct response (logistic metric, no 1.7 — matches irt/theta.py)."""
    import math
    z = max(-35.0, min(35.0, q.a * (theta - q.b)))
    return q.c + (1 - q.c) / (1 + math.exp(-z))
