"""
bkt_mastery.py — per-student, per-topic BKT mastery for the portal.

The portal stores one P(known) per (student, topic). After each completed
quiz attempt it sends that stored state plus the attempt's answers, in the
order they were given, and this module runs the BKT engine over them.

IRT feeds BKT in two places:
  * cold start: with no stored state, P(L0) is the 3PL/2PL-implied accuracy
    at the student's theta on this attempt's items (seed_p_l0_from_irt with
    zero observations, so the answers are not counted twice);
  * per item: P(G) and P(S) come from the item's a/b/c at the student's
    theta, and P(T) is scaled by the mean difficulty of the attempt's items.

`theta` should be the ability estimate from BEFORE this attempt, so the same
answers do not shape both the parameters and the update.
"""

from __future__ import annotations

import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import List, Optional, Sequence

_IRT_BKT_ROOT = Path(__file__).resolve().parent.parent
_BKT_ENGINE_DIR = _IRT_BKT_ROOT / "bkt-engine"
if str(_BKT_ENGINE_DIR) not in sys.path:
    sys.path.insert(0, str(_BKT_ENGINE_DIR))

from bkt import (  # noqa: E402
    MASTERY_THRESHOLD,
    BKTEngine,
    BKTSkillParameters,
    BKTState,
    defaults,
    derive_p_g_from_irt,
    derive_p_s_from_irt,
    derive_p_t_from_difficulty,
    seed_p_l0_from_irt,
)
from bkt.config import P_L_CLAMP_MAX, P_L_CLAMP_MIN, SEED_PRIOR_MAX, SEED_PRIOR_MIN  # noqa: E402

# Shared with the IRT evaluator and Node (adaptiveService.ts) so a status
# means the same thing everywhere.
PROGRESSING_CUTOFF = 0.50


@dataclass
class BktObservation:
    question_id: str
    is_correct: bool
    irt_a: Optional[float] = None
    irt_b: Optional[float] = None
    irt_c: Optional[float] = None
    time_spent_sec: Optional[float] = None


@dataclass
class BktPrior:
    p_known: float
    attempt_count: int = 0
    correct_count: int = 0


@dataclass
class BktStep:
    question_id: str
    is_correct: bool
    p_known_before: float
    p_known_after: float
    p_guess: float
    p_slip: float
    p_learn: float
    flagged_guess: bool


@dataclass
class BktTopicResult:
    p_known_before: float
    p_known: float
    attempt_count: int
    correct_count: int
    is_mastered: bool
    status: str
    seeded_from_irt: bool
    mastery_threshold: float
    steps: List[BktStep] = field(default_factory=list)

    def to_dict(self) -> dict:
        return {
            "p_known_before": round(self.p_known_before, 4),
            "p_known": round(self.p_known, 4),
            "attempt_count": self.attempt_count,
            "correct_count": self.correct_count,
            "is_mastered": self.is_mastered,
            "status": self.status,
            "seeded_from_irt": self.seeded_from_irt,
            "mastery_threshold": self.mastery_threshold,
            "steps": [
                {
                    "question_id": s.question_id,
                    "is_correct": s.is_correct,
                    "p_known_before": round(s.p_known_before, 4),
                    "p_known_after": round(s.p_known_after, 4),
                    "p_guess": round(s.p_guess, 4),
                    "p_slip": round(s.p_slip, 4),
                    "p_learn": round(s.p_learn, 4),
                    "flagged_guess": s.flagged_guess,
                }
                for s in self.steps
            ],
        }


def classify(p_known: float, threshold: float = MASTERY_THRESHOLD) -> str:
    if p_known >= threshold:
        return "MASTERED"
    if p_known >= PROGRESSING_CUTOFF:
        return "PROGRESSING"
    return "NEEDS_REVISION"


def _has_irt(obs: BktObservation) -> bool:
    return obs.irt_b is not None and obs.irt_a is not None and obs.irt_a > 0


def _clamp_p_l(p: float) -> float:
    return max(P_L_CLAMP_MIN, min(P_L_CLAMP_MAX, p))


def _item_params(obs: BktObservation, theta: float, p_t: float, p_l0: float, skill_id: str) -> BKTSkillParameters:
    if not _has_irt(obs):
        base = defaults(skill_id)
        return BKTSkillParameters(p_l0=p_l0, p_t=p_t, p_g=base.p_g, p_s=base.p_s, skill_id=skill_id)
    c = obs.irt_c if obs.irt_c is not None else 0.0
    return BKTSkillParameters(
        p_l0=p_l0,
        p_t=p_t,
        p_g=derive_p_g_from_irt(theta, obs.irt_b, obs.irt_a, c=c),
        p_s=derive_p_s_from_irt(theta, obs.irt_b, obs.irt_a, c=c),
        skill_id=skill_id,
        irt_derived=True,
    )


def update_topic_mastery(
    *,
    student_id: str,
    topic_id: str,
    theta: float,
    observations: Sequence[BktObservation],
    prior: Optional[BktPrior] = None,
    theta_se: Optional[float] = None,
    mastery_threshold: float = MASTERY_THRESHOLD,
) -> BktTopicResult:
    """Run BKT over one attempt's answers for one topic, starting from `prior`."""
    irt_obs = [o for o in observations if _has_irt(o)]
    difficulties = [float(o.irt_b) for o in irt_obs]
    mean_b = sum(difficulties) / len(difficulties) if difficulties else 0.0
    p_t = derive_p_t_from_difficulty(mean_b) if difficulties else defaults(topic_id).p_t

    seeded = False
    if prior is not None:
        p_start = _clamp_p_l(prior.p_known)
        attempts, correct = max(0, prior.attempt_count), max(0, prior.correct_count)
        correct = min(correct, attempts)
    else:
        if difficulties:
            se = theta_se if theta_se is not None and theta_se > 0 else None
            p_start = seed_p_l0_from_irt(theta, difficulties, 0, 0, theta_se=se)
            seeded = True
        else:
            p_start = defaults(topic_id).p_l0
        attempts, correct = 0, 0

    p_l0 = max(SEED_PRIOR_MIN, min(SEED_PRIOR_MAX, p_start))
    state = BKTState(
        student_id=student_id,
        skill_id=topic_id,
        p_l=p_start,
        attempt_count=attempts,
        correct_count=correct,
        is_mastered=p_start >= mastery_threshold,
        mastery_threshold_used=mastery_threshold,
    )

    steps: List[BktStep] = []
    for obs in observations:
        params = _item_params(obs, theta, p_t, p_l0, topic_id)
        rt_ms = int(obs.time_spent_sec * 1000) if obs.time_spent_sec and obs.time_spent_sec > 0 else None
        res = BKTEngine.update(
            state,
            obs.is_correct,
            params,
            response_time_ms=rt_ms,
            theta=theta if _has_irt(obs) else None,
            difficulty=obs.irt_b if _has_irt(obs) else None,
            discrimination=obs.irt_a if _has_irt(obs) else None,
        )
        steps.append(BktStep(
            question_id=obs.question_id,
            is_correct=obs.is_correct,
            p_known_before=res.previous_p_l,
            p_known_after=res.new_state.p_l,
            p_guess=res.p_g_used,
            p_slip=res.p_s_used,
            p_learn=res.p_t_used,
            flagged_guess=res.was_flagged_guess,
        ))
        state = res.new_state

    return BktTopicResult(
        p_known_before=p_start,
        p_known=state.p_l,
        attempt_count=state.attempt_count,
        correct_count=state.correct_count,
        is_mastered=state.p_l >= mastery_threshold,
        status=classify(state.p_l, mastery_threshold),
        seeded_from_irt=seeded,
        mastery_threshold=mastery_threshold,
        steps=steps,
    )
