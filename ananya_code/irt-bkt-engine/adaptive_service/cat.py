"""
Computerised adaptive testing (CAT) — next-item selection for the quiz portal.

Starting point (the student's mastery of this topic):
  the prior is centred on the student's overall theta, then updated with
  every answer they gave to this topic's questions in earlier attempts
  (`history`). A student who has done well on this topic before starts
  higher than their overall ability suggests, and vice versa. With no
  history, the prior is the overall theta with the post-quiz evaluator's
  prior (so the running estimate and the final theta agree).

After every answer:
  1. re-estimate ability by EAP over this quiz's answers so far, from that
     starting point;
  2. stop if the maximum length is reached, the pool is exhausted, or — once
     the minimum length is reached — the estimate is precise enough (SE below
     target);
  3. otherwise give the unasked item with the most Fisher information at the
     current estimate, chosen at random among the top `randomesque` items so
     students with similar ability don't all see the same sequence
     (exposure control, Kingsbury & Zara 1989). Items the student answered
     in earlier attempts (`seen_before`) are skipped while unseen ones remain.

The portal owns state (which items were asked, the answers); this module is
stateless so it can be unit-tested and reused by simulations.
"""
from __future__ import annotations

import math
import random
from dataclasses import dataclass, field
from typing import List, Optional, Sequence, Tuple

from irt.calibration import estimate_theta_eap, icc_3pl
from irt.evaluation import fisher_information_3pl
from irt.theta import AnswerRecord

from .evaluator import DEFAULT_C_3PL, DRIFT_SD


@dataclass(frozen=True)
class CatItem:
    question_id: str
    a: float
    b: float
    c: float = DEFAULT_C_3PL


@dataclass(frozen=True)
class CatConfig:
    min_items: int = 6
    max_items: int = 12
    se_target: float = 0.40
    randomesque: int = 3


@dataclass
class CatStep:
    theta: float
    theta_se: float
    next_question_id: Optional[str]
    done: bool
    reason: str                      # "continue" | "max_items" | "se_target" | "pool_exhausted"
    n_answered: int
    information: Optional[float] = None   # Fisher information of the chosen item at theta
    candidates: List[str] = field(default_factory=list)
    start_theta: Optional[float] = None   # starting estimate for this topic (before this quiz's answers)
    start_source: str = "overall"         # "topic_history" | "overall"
    history_used: int = 0                 # earlier answers on this topic that set the start


def prior_for(current_theta: float, current_theta_se: float) -> Tuple[float, float]:
    """Same prior as AdaptiveServiceEvaluator.evaluate (stored theta + drift)."""
    sd = math.sqrt(max(1e-3, min(float(current_theta_se), 1.0)) ** 2 + DRIFT_SD ** 2)
    return float(current_theta), sd


def estimate(answered: Sequence[Tuple[CatItem, bool]], prior_mean: float, prior_sd: float) -> Tuple[float, float]:
    if not answered:
        return prior_mean, prior_sd
    params = {it.question_id: (it.a, it.b, it.c) for it, _ in answered}
    res, _, _ = estimate_theta_eap(
        [AnswerRecord(it.question_id, bool(ok)) for it, ok in answered],
        params, prior_mean=prior_mean, prior_sd=prior_sd,
    )
    return float(res.theta), float(res.standard_error)


def topic_start(
    history: Sequence[Tuple[CatItem, bool]],
    current_theta: float,
    current_theta_se: float,
) -> Tuple[float, float, str]:
    """
    Starting prior for this topic: overall theta updated with the student's
    earlier answers on the topic. A wide (sd 1) prior around overall theta
    lets the topic evidence dominate once there are a few answers.
    Returns (prior_mean, prior_sd, source).
    """
    if not history:
        mean, sd = prior_for(current_theta, current_theta_se)
        return mean, sd, "overall"
    t, se = estimate(history, float(current_theta), 1.0)
    return t, math.sqrt(se ** 2 + DRIFT_SD ** 2), "topic_history"


def next_step(
    answered: Sequence[Tuple[CatItem, bool]],
    pool: Sequence[CatItem],
    current_theta: float = 0.0,
    current_theta_se: float = 1.0,
    config: CatConfig = CatConfig(),
    rng: Optional[random.Random] = None,
    history: Sequence[Tuple[CatItem, bool]] = (),
    seen_before: Sequence[str] = (),
) -> CatStep:
    rng = rng or random.Random()
    prior_mean, prior_sd, source = topic_start(history, current_theta, current_theta_se)
    theta, se = estimate(answered, prior_mean, prior_sd)
    n = len(answered)
    asked = {it.question_id for it, _ in answered}
    remaining = [it for it in pool if it.question_id not in asked]
    # Prefer questions the student hasn't answered in earlier attempts.
    seen = set(seen_before)
    fresh = [it for it in remaining if it.question_id not in seen]
    candidates_pool = fresh or remaining
    start = dict(start_theta=round(prior_mean, 4), start_source=source, history_used=len(history))

    def stop(reason: str) -> CatStep:
        return CatStep(round(theta, 4), round(se, 4), None, True, reason, n, **start)

    if n >= config.max_items:
        return stop("max_items")
    if not remaining:
        return stop("pool_exhausted")
    if n >= config.min_items and se <= config.se_target:
        return stop("se_target")

    ranked = sorted(candidates_pool, key=lambda it: -fisher_information_3pl(theta, it.a, it.b, it.c))
    top = ranked[: max(1, config.randomesque)]
    choice = rng.choice(top)
    return CatStep(
        round(theta, 4), round(se, 4), choice.question_id, False, "continue", n,
        information=round(fisher_information_3pl(theta, choice.a, choice.b, choice.c), 4),
        candidates=[it.question_id for it in top],
        **start,
    )


def expected_score(theta: float, items: Sequence[CatItem]) -> float:
    """IRT true score: expected number correct on `items` at ability theta."""
    return float(sum(icc_3pl(theta, it.a, it.b, it.c) for it in items))
