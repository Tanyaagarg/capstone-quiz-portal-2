"""
evaluator.py — Phase 2 production adaptive evaluator.

Replaces the placeholder heuristic in demo_ui/backend.py with:
1. Calibrated 3PL item bank keyed by database `question_id` (`item_bank_chc_v1.json`).
2. EAP theta estimation centered on `current_theta` (`prior_mean=current_theta`).
3. Per-domain/topic IRT mastery probabilities P(theta >= cut_score | responses).
4. Shared mastery status cutoffs aligned with Node (`>= 0.85` MASTERED, `>= 0.50` PROGRESSING).
"""

from __future__ import annotations

import logging
import math
import sys
from collections import defaultdict
from dataclasses import dataclass
from pathlib import Path
from typing import Dict, Iterable, List, Mapping, Optional, Sequence, Tuple

import numpy as np

logger = logging.getLogger(__name__)

_IRT_BKT_ROOT = Path(__file__).resolve().parent.parent
_IRT_ENGINE_DIR = _IRT_BKT_ROOT / "irt-engine"
if str(_IRT_ENGINE_DIR) not in sys.path:
    sys.path.insert(0, str(_IRT_ENGINE_DIR))

from irt.calibration import CalibratedItem, DEFAULT_C_3PL, estimate_theta_eap, load_item_bank
from irt.theta import AnswerRecord

# Shared cutoffs aligned with tanya_code/capstone-quiz-portal/backend/src/services/adaptiveService.ts
MASTERY_CUTOFF = 0.85
PROGRESSING_CUTOFF = 0.50
THETA_MASTERY_CUT_SCORE = 0.0
DRIFT_SD = 0.3  # allows real ability change between sessions

DEFAULT_CHC_BANK_PATH = _IRT_ENGINE_DIR / "data" / "item_bank_chc_v1.json"


def classify_mastery(mastery_probability: float) -> str:
    """Classify mastery probability using shared Node/Python cutoffs."""
    if mastery_probability >= MASTERY_CUTOFF:
        return "MASTERED"
    if mastery_probability >= PROGRESSING_CUTOFF:
        return "PROGRESSING"
    return "NEEDS_REVISION"


@dataclass(frozen=True)
class AnswerInput:
    question_id: str
    topic_id: str
    is_correct: bool
    time_spent: float = 0.0
    answer_changes: int = 0


@dataclass(frozen=True)
class AdaptiveEvaluationResponse:
    user_id: str
    new_theta: float
    theta_se: float
    mastery_probability: float
    mastery_status: str
    topic_masteries: Dict[str, float]
    prerequisite_gaps: List[str]
    n_uncalibrated: int = 0

    def to_dict(self) -> Dict[str, object]:
        return {
            "user_id": self.user_id,
            "new_theta": self.new_theta,
            "theta_se": self.theta_se,
            "mastery_probability": self.mastery_probability,
            "mastery_status": self.mastery_status,
            "topic_masteries": self.topic_masteries,
            "prerequisite_gaps": self.prerequisite_gaps,
            "n_uncalibrated": self.n_uncalibrated,
        }


class AdaptiveItemBank:
    """Item parameter lookup keyed by database `question_id`."""

    def __init__(
        self,
        items: Mapping[str, CalibratedItem],
        fallback_a: float = 1.0,
        fallback_b: float = 0.0,
        fallback_c: float = DEFAULT_C_3PL,
    ) -> None:
        self._items: Dict[str, CalibratedItem] = dict(items)
        self._fallback = (fallback_a, fallback_b, fallback_c)

    @classmethod
    def from_json(
        cls,
        json_path: str | Path = DEFAULT_CHC_BANK_PATH,
        extra_items: Optional[Mapping[str, Tuple[float, float, float]]] = None,
    ) -> "AdaptiveItemBank":
        loaded: Dict[str, CalibratedItem] = {}
        path = Path(json_path)
        if path.exists():
            loaded.update(load_item_bank(path))
        if extra_items:
            for qid, (a, b, c) in extra_items.items():
                if qid not in loaded:
                    loaded[qid] = CalibratedItem(
                        question_id=qid, a=a, b=b, c=c, a_se=0.0, b_se=0.0
                    )
        return cls(loaded)

    def get_tuple(self, question_id: str) -> Tuple[float, float, float]:
        item = self._items.get(question_id)
        if item is None:
            return self._fallback
        return (item.a, item.b, item.c)

    def topic_for(self, question_id: str, fallback: str) -> str:
        item = self._items.get(question_id)
        return item.chapter if item is not None and item.chapter else fallback

    def __len__(self) -> int:
        return len(self._items)

    def __contains__(self, question_id: str) -> bool:
        return question_id in self._items


def _p_above_cut(grid: np.ndarray, post: np.ndarray, cut_score: float) -> float:
    """Compute P(theta >= cut_score | responses) from EAP posterior weights."""
    return float(np.sum(post[grid >= cut_score]))


class AdaptiveServiceEvaluator:
    """Stateless evaluator for `/api/v1/adaptive/evaluate`."""

    def __init__(
        self,
        item_bank: AdaptiveItemBank,
        prior_sd: float = 1.0,
        cut_score: float = THETA_MASTERY_CUT_SCORE,
    ) -> None:
        self.item_bank = item_bank
        self.prior_sd = prior_sd
        self.cut_score = cut_score

    def evaluate(
        self,
        user_id: str,
        current_theta: float,
        answers: Sequence[AnswerInput],
        current_theta_se: float = 1.0,
    ) -> AdaptiveEvaluationResponse:
        if not answers:
            return AdaptiveEvaluationResponse(
                user_id=user_id,
                new_theta=round(float(current_theta), 4),
                theta_se=round(float(current_theta_se), 4),
                mastery_probability=0.5,
                mastery_status=classify_mastery(0.5),
                topic_masteries={},
                prerequisite_gaps=[],
                n_uncalibrated=0,
            )

        n_uncalibrated = sum(
            1 for ans in answers if ans.question_id not in self.item_bank
        )
        if n_uncalibrated > 0:
            logger.warning(
                "Received %d/%d uncalibrated question_id(s) for user_id=%s",
                n_uncalibrated,
                len(answers),
                user_id,
            )

        if n_uncalibrated == len(answers):
            return AdaptiveEvaluationResponse(
                user_id=user_id,
                new_theta=round(float(current_theta), 4),
                theta_se=round(float(current_theta_se), 4),
                mastery_probability=0.5,
                mastery_status=classify_mastery(0.5),
                topic_masteries={},
                prerequisite_gaps=[],
                n_uncalibrated=n_uncalibrated,
            )

        prior_sd = math.sqrt(max(1e-3, min(float(current_theta_se), 1.0)) ** 2 + DRIFT_SD ** 2)

        params_map = {
            ans.question_id: self.item_bank.get_tuple(ans.question_id)
            for ans in answers
        }
        all_records = [AnswerRecord(ans.question_id, ans.is_correct) for ans in answers]

        eap_all, grid, post_all = estimate_theta_eap(
            all_records,
            params_map,
            prior_mean=float(current_theta),
            prior_sd=prior_sd,
        )
        overall_mastery = _p_above_cut(grid, post_all, self.cut_score)

        # Group by calibrated chapter when available, falling back to Node's topic_id
        by_topic: Dict[str, List[AnswerRecord]] = defaultdict(list)
        for ans in answers:
            topic_key = self.item_bank.topic_for(ans.question_id, ans.topic_id)
            by_topic[topic_key].append(AnswerRecord(ans.question_id, ans.is_correct))

        topic_masteries: Dict[str, float] = {}
        for topic_id, recs in by_topic.items():
            _, t_grid, t_post = estimate_theta_eap(
                recs,
                params_map,
                prior_mean=float(current_theta),
                prior_sd=prior_sd,
            )
            topic_masteries[topic_id] = round(_p_above_cut(t_grid, t_post, self.cut_score), 4)

        prereq_gaps = [
            tid for tid, m_prob in topic_masteries.items() if m_prob < PROGRESSING_CUTOFF
        ]

        return AdaptiveEvaluationResponse(
            user_id=user_id,
            new_theta=round(eap_all.theta, 4),
            theta_se=round(eap_all.standard_error, 4),
            mastery_probability=round(overall_mastery, 4),
            mastery_status=classify_mastery(overall_mastery),
            topic_masteries=topic_masteries,
            prerequisite_gaps=prereq_gaps,
            n_uncalibrated=n_uncalibrated,
        )


def load_default_evaluator(
    extra_items: Optional[Mapping[str, Tuple[float, float, float]]] = None,
) -> AdaptiveServiceEvaluator:
    """Create an AdaptiveServiceEvaluator backed by `item_bank_chc_v1.json`."""
    bank = AdaptiveItemBank.from_json(DEFAULT_CHC_BANK_PATH, extra_items=extra_items)
    return AdaptiveServiceEvaluator(bank)
