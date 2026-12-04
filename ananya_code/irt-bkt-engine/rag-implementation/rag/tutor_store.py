"""
tutor_store.py — Persistent tutor state (SQLite).

Two jobs:

1. Shared response cache
   Tutor text depends on the *situation* (question, chosen option, ability and
   mastery band, prerequisite gaps, explanation approach…), not on who the
   student is. Every student in the same situation gets the same — reviewed,
   correct — explanation, generated once. Rows survive restarts, are shared by
   all server workers, and can be pre-generated offline (scripts/pregenerate.py),
   reviewed by a teacher, or flagged so they are regenerated.

2. Explanation-approach history (per student × topic)
   Which way of explaining a topic each student was given, and their answers on
   that topic afterwards. If a student gets the topic wrong again after an
   explanation, that approach "didn't help" and the next explanation takes a
   different route; an approach followed by an all-correct attempt "helped"
   and is preferred next time.
"""

import os
import sqlite3
import time
from contextlib import contextmanager
from dataclasses import dataclass, field
from typing import Dict, Iterator, List, Optional, Sequence

from .config import TUTOR_STATE_DB

# ══════════════════════════════════════════════════════════════════════════════
# Explanation approaches
# ══════════════════════════════════════════════════════════════════════════════

APPROACHES: Dict[str, Dict[str, str]] = {
    "analogy": {
        "title": "Think of it like this",
        "step": "Give ONE everyday analogy and map each part of it onto a physical quantity, then state the actual principle with a citation.",
        "label": "an everyday analogy",
        "directive": (
            "Explain through ONE everyday analogy (water pipes, traffic, cricket, kitchen…). Map each "
            "part of the analogy explicitly onto a physical quantity, then state the actual principle "
            "in physics terms."
        ),
    },
    "worked_example": {
        "title": "Worked example",
        "step": "Work a short example with simple numbers of your own (or from a WORKED EXAMPLE excerpt): write the formula, substitute values with units, compute, then state the general rule it shows.",
        "label": "a worked numerical example",
        "directive": (
            "Teach through a short worked example with simple numbers (use a WORKED EXAMPLE excerpt if "
            "one is given): set up, substitute with units, compute, then state the general rule the "
            "example shows."
        ),
    },
    "principle_first": {
        "title": "The law",
        "step": "State the governing law or definition with a citation, then reason with it: which quantities change, which stay constant, and by what factor.",
        "label": "the governing law and proportional reasoning",
        "directive": (
            "Start from the governing law or definition, then reason with it precisely: which "
            "quantities change, which stay constant, and by what factor. Apply that to the question."
        ),
    },
    "contrast": {
        "title": "Your reasoning vs the correct reasoning",
        "step": "Write two short side-by-side lines: 'Your reasoning: …' (the step-by-step thinking that leads to their option) and 'Correct reasoning: …'. Then name the exact step where they split.",
        "label": "a side-by-side comparison of their reasoning with the correct reasoning",
        "directive": (
            "Put their reasoning and the correct reasoning side by side (\"If you think …, you get …; "
            "but actually …\"). Pinpoint the exact step where the two diverge and why."
        ),
    },
    "prerequisite_rebuild": {
        "title": "Back to basics",
        "step": "Re-teach the basic idea this question depends on (use a PREREQUISITE excerpt if given) in plain words, then build up to this question in 2–3 small steps.",
        "label": "going back to the underlying basics",
        "directive": (
            "Go one step back: re-teach the underlying basic idea this topic depends on (use a "
            "PREREQUISITE excerpt if given) in plain words, then build up to this question in small "
            "steps."
        ),
    },
}

# Order in which approaches are tried, per ability band. The first entry is
# what a student meets the first time, so it is also what pre-generation covers.
APPROACH_LADDER: Dict[str, List[str]] = {
    "foundational": ["analogy", "worked_example", "prerequisite_rebuild", "contrast", "principle_first"],
    "intermediate": ["worked_example", "contrast", "analogy", "prerequisite_rebuild", "principle_first"],
    "advanced": ["principle_first", "contrast", "worked_example", "analogy", "prerequisite_rebuild"],
}


@dataclass
class ApproachPlan:
    approach: Optional[str]
    failed: List[str] = field(default_factory=list)   # approaches that didn't help, most recent first
    helped: Optional[str] = None                      # most recent approach that did help


# ══════════════════════════════════════════════════════════════════════════════
# SQLite plumbing
# ══════════════════════════════════════════════════════════════════════════════

_SCHEMA = """
CREATE TABLE IF NOT EXISTS response_cache (
    key            TEXT PRIMARY KEY,
    text           TEXT NOT NULL,
    mode           TEXT,
    question_id    TEXT,
    question_text  TEXT,
    student_answer TEXT,
    is_correct     INTEGER,
    hint_level     INTEGER,
    topic          TEXT,
    ability        TEXT,
    mastery        TEXT,
    approach       TEXT,
    model          TEXT,
    origin         TEXT,            -- live | pregen
    created_at     REAL,
    last_hit_at    REAL,
    hits           INTEGER DEFAULT 0,
    reviewed       INTEGER DEFAULT 0, -- teacher has checked it
    flagged        INTEGER DEFAULT 0  -- teacher rejected it: ignored and regenerated
);
CREATE INDEX IF NOT EXISTS idx_cache_question ON response_cache(question_id);

CREATE TABLE IF NOT EXISTS explanation_log (
    student_id  TEXT NOT NULL,
    topic       TEXT NOT NULL,
    attempt_id  TEXT NOT NULL,
    event_at    REAL NOT NULL,      -- when the student answered (attempt time), not when the review was opened
    approach    TEXT NOT NULL,
    created_at  REAL,
    PRIMARY KEY (student_id, topic, attempt_id)
);

CREATE TABLE IF NOT EXISTS answer_log (
    student_id  TEXT NOT NULL,
    topic       TEXT NOT NULL,
    attempt_id  TEXT NOT NULL,
    question_key TEXT NOT NULL,
    event_at    REAL NOT NULL,
    is_correct  INTEGER NOT NULL,
    PRIMARY KEY (student_id, topic, attempt_id, question_key)
);
"""

_initialised = set()


@contextmanager
def _conn() -> Iterator[sqlite3.Connection]:
    path = TUTOR_STATE_DB
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    con = sqlite3.connect(path, timeout=15)
    con.row_factory = sqlite3.Row
    try:
        if path not in _initialised:
            con.execute("PRAGMA journal_mode=WAL")
            con.executescript(_SCHEMA)
            _initialised.add(path)
        yield con
        con.commit()
    finally:
        con.close()


def _safe(fn, default=None):
    """State is an optimisation: never let a DB problem break a tutor reply."""
    def wrapper(*a, **kw):
        try:
            return fn(*a, **kw)
        except sqlite3.Error as e:
            print(f"WARNING: tutor_store.{fn.__name__} failed: {e}")
            return default
    wrapper.__name__ = fn.__name__
    wrapper.__doc__ = fn.__doc__
    return wrapper


# ══════════════════════════════════════════════════════════════════════════════
# Response cache
# ══════════════════════════════════════════════════════════════════════════════

@_safe
def cache_get(key: str) -> Optional[str]:
    with _conn() as con:
        row = con.execute("SELECT text FROM response_cache WHERE key=? AND flagged=0", (key,)).fetchone()
        if not row:
            return None
        con.execute("UPDATE response_cache SET hits=hits+1, last_hit_at=? WHERE key=?", (time.time(), key))
        return row["text"]


@_safe
def cache_put(key: str, text: str, meta: Dict[str, object]) -> None:
    cols = ["question_id", "question_text", "student_answer", "is_correct", "hint_level", "topic",
            "ability", "mastery", "approach", "model", "origin", "mode"]
    vals = [meta.get(c) for c in cols]
    with _conn() as con:
        con.execute(
            f"INSERT INTO response_cache (key, text, {', '.join(cols)}, created_at, flagged, reviewed) "
            f"VALUES (?, ?, {', '.join('?' * len(cols))}, ?, 0, 0) "
            "ON CONFLICT(key) DO UPDATE SET text=excluded.text, origin=excluded.origin, "
            "created_at=excluded.created_at, flagged=0, reviewed=0",
            [key, text, *vals, time.time()],
        )


@_safe
def cache_has(key: str) -> bool:
    with _conn() as con:
        return con.execute("SELECT 1 FROM response_cache WHERE key=? AND flagged=0", (key,)).fetchone() is not None


@_safe
def cache_set_flag(key: str, *, flagged: Optional[bool] = None, reviewed: Optional[bool] = None) -> bool:
    sets, args = [], []
    if flagged is not None:
        sets.append("flagged=?"); args.append(int(flagged))
    if reviewed is not None:
        sets.append("reviewed=?"); args.append(int(reviewed))
    if not sets:
        return False
    with _conn() as con:
        cur = con.execute(f"UPDATE response_cache SET {', '.join(sets)} WHERE key LIKE ?", [*args, key + "%"])
        return cur.rowcount > 0


@_safe
def cache_rows(where: str = "1=1", args: Sequence = ()) -> List[Dict[str, object]]:
    with _conn() as con:
        return [dict(r) for r in con.execute(
            f"SELECT * FROM response_cache WHERE {where} ORDER BY question_id, mode, student_answer, ability, mastery",
            tuple(args))]


@_safe
def cache_stats() -> Dict[str, object]:
    with _conn() as con:
        r = con.execute(
            "SELECT COUNT(*) n, SUM(hits) hits, SUM(origin='pregen') pregen, SUM(reviewed) reviewed, "
            "SUM(flagged) flagged, COUNT(DISTINCT question_id) questions FROM response_cache"
        ).fetchone()
        by_mode = {row["mode"]: row["n"] for row in con.execute(
            "SELECT mode, COUNT(*) n FROM response_cache GROUP BY mode")}
        students = con.execute("SELECT COUNT(DISTINCT student_id) FROM explanation_log").fetchone()[0]
        return {**{k: (r[k] or 0) for k in r.keys()}, "by_mode": by_mode, "students_with_history": students}


@_safe
def cache_clear(origin: Optional[str] = None) -> int:
    with _conn() as con:
        cur = (con.execute("DELETE FROM response_cache WHERE origin=?", (origin,)) if origin
               else con.execute("DELETE FROM response_cache"))
        return cur.rowcount


# ══════════════════════════════════════════════════════════════════════════════
# Approach history
# ══════════════════════════════════════════════════════════════════════════════

@_safe
def record_answer(student_id: str, topic: str, attempt_id: str, question_key: str,
                  event_at: float, is_correct: bool) -> None:
    with _conn() as con:
        con.execute(
            "INSERT OR REPLACE INTO answer_log VALUES (?, ?, ?, ?, ?, ?)",
            (student_id, topic, attempt_id, question_key, event_at, int(bool(is_correct))),
        )


def _outcomes(con: sqlite3.Connection, student_id: str, topic: str, before: float
              ) -> List[Dict[str, object]]:
    """
    Every approach this student was given on this topic before `before`, with
    its outcome judged by the NEXT attempt on the topic after it:
    any wrong answer → "failed", all correct → "helped", no later attempt yet → None.
    """
    logs = con.execute(
        "SELECT approach, attempt_id, event_at FROM explanation_log "
        "WHERE student_id=? AND topic=? AND event_at < ? ORDER BY event_at",
        (student_id, topic, before),
    ).fetchall()
    out = []
    for lg in logs:
        nxt = con.execute(
            "SELECT attempt_id, MIN(event_at) t FROM answer_log WHERE student_id=? AND topic=? "
            "AND event_at > ? AND attempt_id != ? GROUP BY attempt_id ORDER BY t LIMIT 1",
            (student_id, topic, lg["event_at"], lg["attempt_id"]),
        ).fetchone()
        outcome = None
        if nxt:
            # The portal's per-attempt summary is authoritative when present
            # (adaptive attempts judge success by mastery, not all-correct);
            # otherwise any wrong answer in that attempt means it didn't help.
            summary = con.execute(
                "SELECT is_correct FROM answer_log WHERE student_id=? AND topic=? AND attempt_id=? "
                "AND question_key='__summary__'",
                (student_id, topic, nxt["attempt_id"]),
            ).fetchone()
            if summary is not None:
                wrong = 0 if summary["is_correct"] else 1
            else:
                wrong = con.execute(
                    "SELECT COUNT(*) FROM answer_log WHERE student_id=? AND topic=? AND attempt_id=? AND is_correct=0",
                    (student_id, topic, nxt["attempt_id"]),
                ).fetchone()[0]
            outcome = "failed" if wrong else "helped"
        out.append({"approach": lg["approach"], "event_at": lg["event_at"], "outcome": outcome})
    return out


def _plan_from_history(history: List[Dict[str, object]], ability: str) -> ApproachPlan:
    ladder = APPROACH_LADDER.get(ability, APPROACH_LADDER["intermediate"])
    latest: Dict[str, Dict[str, object]] = {}   # latest use of each approach
    judged: Dict[str, Dict[str, object]] = {}   # latest use with a known outcome
    for h in history:                           # chronological
        latest[h["approach"]] = h
        if h["outcome"] is not None:
            judged[h["approach"]] = h
    by_recent = sorted(judged.items(), key=lambda kv: -kv[1]["event_at"])
    failed = [a for a, h in by_recent if h["outcome"] == "failed"]
    helped = next((a for a, h in by_recent if h["outcome"] == "helped"), None)

    if helped:                               # it worked for this student before — use it again
        choice = helped
    else:
        untried = [a for a in ladder if a not in latest]
        pending = [a for a in ladder if a in latest and a not in judged]
        if pending:                          # given, but no later attempt to judge it yet
            choice = pending[0]
        elif untried:
            choice = untried[0]
        else:                                # everything has failed once: cycle, least recent first
            choice = min(latest, key=lambda a: latest[a]["event_at"])
    return ApproachPlan(choice, [a for a in failed if a != choice], helped)


@_safe
def plan_approach(student_id: str, topic: str, attempt_id: str, event_at: float,
                  ability: str) -> ApproachPlan:
    """Approach for a wrong answer in this attempt (same attempt → same approach)."""
    with _conn() as con:
        existing = con.execute(
            "SELECT approach FROM explanation_log WHERE student_id=? AND topic=? AND attempt_id=?",
            (student_id, topic, attempt_id),
        ).fetchone()
        plan = _plan_from_history(_outcomes(con, student_id, topic, event_at), ability)
        if existing:
            plan.approach = existing["approach"]
            plan.failed = [a for a in plan.failed if a != plan.approach]
        return plan


@_safe
def record_approach(student_id: str, topic: str, attempt_id: str, event_at: float, approach: str) -> None:
    with _conn() as con:
        con.execute(
            "INSERT OR IGNORE INTO explanation_log VALUES (?, ?, ?, ?, ?, ?)",
            (student_id, topic, attempt_id, event_at, approach, time.time()),
        )


@_safe
def preferred_approach(student_id: str, topic: str) -> Optional[str]:
    """For chat: the approach that most recently helped this student on this topic."""
    with _conn() as con:
        return _plan_from_history(_outcomes(con, student_id, topic, time.time() + 1), "intermediate").helped


@_safe
def approach_history(student_id: str, topic: Optional[str] = None) -> List[Dict[str, object]]:
    with _conn() as con:
        topics = [topic] if topic else [r[0] for r in con.execute(
            "SELECT DISTINCT topic FROM explanation_log WHERE student_id=?", (student_id,))]
        out = []
        for t in topics:
            for h in _outcomes(con, student_id, t, time.time() + 1):
                out.append({"topic": t, **h})
        return out


def topic_key(name: Optional[str]) -> str:
    return (name or "").strip().lower()
