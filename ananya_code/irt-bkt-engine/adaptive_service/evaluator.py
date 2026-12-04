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

from scipy.optimize import brentq
from scipy.stats import norm

_IRT_BKT_ROOT = Path(__file__).resolve().parent.parent
_IRT_ENGINE_DIR = _IRT_BKT_ROOT / "irt-engine"
if str(_IRT_ENGINE_DIR) not in sys.path:
    sys.path.insert(0, str(_IRT_ENGINE_DIR))

from irt.calibration import CalibratedItem, DEFAULT_C_3PL, estimate_theta_eap, icc_3pl, load_item_bank
from irt.cluster_priors import ClusterPriorsModel, load_cluster_priors
from irt.theta import AnswerRecord

# Shared cutoffs aligned with tanya_code/capstone-quiz-portal/backend/src/services/adaptiveService.ts
MASTERY_CUTOFF = 0.85
PROGRESSING_CUTOFF = 0.50
THETA_MASTERY_CUT_SCORE = 0.0
DOMAIN_TARGET_SCORE = 0.70
GAP_Z_THRESHOLD = -1.645  # one-sided alpha = 0.05
MIN_ITEMS_FOR_GAP = 8
DRIFT_SD = 0.3  # allows real ability change between sessions
# Prior spread for a single topic's ability around the overall estimate: wide
# enough that a topic's own answers dominate (same value as cat.topic_start).
TOPIC_PRIOR_SD = 1.0

DEFAULT_CHC_BANK_PATH = _IRT_ENGINE_DIR / "data" / "item_bank_chc_v1.json"
DEFAULT_CLUSTER_PRIORS_PATH = _IRT_ENGINE_DIR / "data" / "cluster_priors.json"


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
    irt_a: Optional[float] = None
    irt_b: Optional[float] = None
    irt_c: Optional[float] = None


@dataclass(frozen=True)
class AdaptiveEvaluationResponse:
    user_id: str
    new_theta: float
    theta_se: float
    mastery_probability: float
    mastery_status: str
    topic_masteries: Dict[str, float]
    prerequisite_gaps: List[str]
    possible_gaps: List[str]
    untestable_domains: List[str]
    domain_z_scores: Dict[str, float]
    gap_summary: str = ""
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
            "possible_gaps": self.possible_gaps,
            "untestable_domains": self.untestable_domains,
            "domain_z_scores": self.domain_z_scores,
            "gap_summary": self.gap_summary,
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

    def items_by_chapter(self) -> Dict[str, List[CalibratedItem]]:
        grouped: Dict[str, List[CalibratedItem]] = defaultdict(list)
        for item in self._items.values():
            if item.chapter:
                grouped[item.chapter].append(item)
        return dict(grouped)

    def __len__(self) -> int:
        return len(self._items)

    def __contains__(self, question_id: str) -> bool:
        return question_id in self._items


def poisson_binomial_cdf(k: int, p: Sequence[float] | np.ndarray) -> float:
    """Exact P(X <= k) for X = sum_j Bernoulli(p_j)."""
    dist = np.zeros(len(p) + 1, dtype=np.float64)
    dist[0] = 1.0
    for pj in p:
        dist[1:] = dist[1:] * (1.0 - pj) + dist[:-1] * pj
        dist[0] *= (1.0 - pj)
    return float(dist[: k + 1].sum())


def compute_domain_cut(
    items: Sequence[CalibratedItem],
    target: float = DOMAIN_TARGET_SCORE,
) -> float:
    """Find theta where expected score on `items` equals `target` (e.g. 70%)."""
    if not items:
        return THETA_MASTERY_CUT_SCORE

    def f(t: float) -> float:
        return float(np.mean([icc_3pl(t, i.a, i.b, i.c) for i in items])) - target

    if f(-4.0) >= 0.0:
        return -4.0
    if f(4.0) <= 0.0:
        return 4.0
    return float(brentq(f, -4.0, 4.0))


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
        cluster_priors: Optional[ClusterPriorsModel] = None,
        overall_items: Optional[Sequence[CalibratedItem]] = None,
    ) -> None:
        self.item_bank = item_bank
        self.prior_sd = prior_sd
        self.cut_score = cut_score
        self.cluster_priors = cluster_priors
        self.domain_cuts: Dict[str, float] = {
            chapter: compute_domain_cut(items, target=DOMAIN_TARGET_SCORE)
            for chapter, items in self.item_bank.items_by_chapter().items()
        }
        # Overall mastery cut: from the items students actually take (the
        # portal bank) when given, else from the whole bank.
        self.overall_cut: float = compute_domain_cut(
            list(overall_items) if overall_items else list(self.item_bank._items.values()),
            target=DOMAIN_TARGET_SCORE,
        )

    def evaluate(
        self,
        user_id: str,
        current_theta: float,
        answers: Sequence[AnswerInput],
        current_theta_se: float = 1.0,
        profile_features: Optional[Sequence[float]] = None,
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
                possible_gaps=[],
                untestable_domains=[],
                domain_z_scores={},
                n_uncalibrated=0,
            )

        def _has_inline_irt(ans: AnswerInput) -> bool:
            return ans.irt_a is not None and ans.irt_b is not None

        calibrated_answers = [
            ans for ans in answers if _has_inline_irt(ans) or ans.question_id in self.item_bank
        ]
        n_uncalibrated = len(answers) - len(calibrated_answers)
        if n_uncalibrated > 0:
            logger.warning(
                "Received %d/%d uncalibrated question_id(s) for user_id=%s",
                n_uncalibrated,
                len(answers),
                user_id,
            )

        if not calibrated_answers:
            return AdaptiveEvaluationResponse(
                user_id=user_id,
                new_theta=round(float(current_theta), 4),
                theta_se=round(float(current_theta_se), 4),
                mastery_probability=0.5,
                mastery_status=classify_mastery(0.5),
                topic_masteries={},
                prerequisite_gaps=[],
                possible_gaps=[],
                untestable_domains=[],
                domain_z_scores={},
                gap_summary="No calibrated questions in submission; ability unchanged.",
                n_uncalibrated=n_uncalibrated,
            )

        if current_theta_se >= 1.0 and self.cluster_priors is not None and profile_features is not None:
            _, prior_mean, prior_sd = self.cluster_priors.predict_prior(profile_features)
        else:
            prior_mean = float(current_theta)
            prior_sd = math.sqrt(max(1e-3, min(float(current_theta_se), 1.0)) ** 2 + DRIFT_SD ** 2)

        params_map = {
            ans.question_id: (
                float(ans.irt_a),
                float(ans.irt_b),
                float(ans.irt_c) if ans.irt_c is not None else DEFAULT_C_3PL,
            )
            if _has_inline_irt(ans)
            else self.item_bank.get_tuple(ans.question_id)
            for ans in calibrated_answers
        }
        ans_topic_map = {
            ans.question_id: self.item_bank.topic_for(ans.question_id, ans.topic_id)
            for ans in calibrated_answers
        }
        all_records = [
            AnswerRecord(ans.question_id, ans.is_correct)
            for ans in calibrated_answers
        ]

        eap_all, grid, post_all = estimate_theta_eap(
            all_records,
            params_map,
            prior_mean=prior_mean,
            prior_sd=prior_sd,
        )
        overall_mastery = _p_above_cut(grid, post_all, self.overall_cut)

        # B1: Criterion-referenced mastery P(theta_k >= cut_k | this topic's responses).
        # Each topic gets its own posterior from its own answers, centred on the
        # overall prior but wider (TOPIC_PRIOR_SD), so acing one topic and
        # failing another gives high and low mastery respectively.
        by_topic: Dict[str, List[AnswerRecord]] = defaultdict(list)
        for ans in calibrated_answers:
            topic_key = self.item_bank.topic_for(ans.question_id, ans.topic_id)
            by_topic[topic_key].append(AnswerRecord(ans.question_id, ans.is_correct))

        topic_masteries: Dict[str, float] = {}
        for topic_id in by_topic:
            cut_k = self.domain_cuts.get(topic_id, self.cut_score)
            _, grid_k, post_k = estimate_theta_eap(
                by_topic[topic_id],
                params_map,
                prior_mean=prior_mean,
                prior_sd=max(prior_sd, TOPIC_PRIOR_SD),
            )
            topic_masteries[topic_id] = round(_p_above_cut(grid_k, post_k, cut_k), 4)

        # B2: Leave-one-domain-out gap detection (domains with >= MIN_ITEMS_FOR_GAP items)
        domain_z_scores: Dict[str, float] = {}
        domain_p_values: Dict[str, float] = {}
        untestable_domains: List[str] = []
        for topic_id, recs_k in by_topic.items():
            if len(recs_k) < MIN_ITEMS_FOR_GAP:
                untestable_domains.append(topic_id)
                continue
            rest = [
                r
                for r in all_records
                if ans_topic_map[r.question_id] != topic_id
            ]
            if not rest:
                continue
            eap_rest, _, _ = estimate_theta_eap(
                rest,
                params_map,
                prior_mean=prior_mean,
                prior_sd=prior_sd,
            )
            p_arr = np.array(
                [icc_3pl(eap_rest.theta, *params_map[r.question_id]) for r in recs_k],
                dtype=np.float64,
            )
            p_deriv_sum = float(
                sum(
                    params_map[r.question_id][0]
                    * (p_j - params_map[r.question_id][2])
                    * (1.0 - p_j)
                    / (1.0 - params_map[r.question_id][2])
                    for r, p_j in zip(recs_k, p_arr)
                )
            )
            obs = int(sum(1 for r in recs_k if r.is_correct))
            var = float(np.sum(p_arr * (1.0 - p_arr))) + (eap_rest.standard_error ** 2) * (
                p_deriv_sum ** 2
            )
            z = (float(obs) - float(np.sum(p_arr))) / math.sqrt(max(var, 1e-12))
            domain_z_scores[topic_id] = round(z, 4)
            domain_p_values[topic_id] = float(norm.cdf(z))

        untestable_domains.sort()

        # Holm step-down across testable domains -> two-tier gaps (confirmed vs possible)
        pv = sorted((p_val, k) for k, p_val in domain_p_values.items())
        m = len(pv)
        confirmed: List[str] = []
        for i, (p_val, k) in enumerate(pv):
            if p_val <= 0.05 / (m - i):
                confirmed.append(k)
            else:
                break
        possible = [k for p_val, k in pv if p_val < 0.05 and k not in confirmed]

        parts: List[str] = []
        if confirmed:
            parts.append(f"Confirmed gap(s) detected in: {', '.join(confirmed)}.")
        if possible:
            parts.append(f"You may want to review: {', '.join(possible)}.")
        if not confirmed and not possible:
            parts.append(
                "No statistical evidence of a domain-specific gap "
                "(3PL guessing floor limits power at lower ability)."
            )
        if untestable_domains:
            parts.append(
                f"Not enough items (<{MIN_ITEMS_FOR_GAP}) to assess: {', '.join(untestable_domains)}."
            )
        gap_summary = " ".join(parts)

        return AdaptiveEvaluationResponse(
            user_id=user_id,
            new_theta=round(eap_all.theta, 4),
            theta_se=round(eap_all.standard_error, 4),
            mastery_probability=round(overall_mastery, 4),
            mastery_status=classify_mastery(overall_mastery),
            topic_masteries=topic_masteries,
            prerequisite_gaps=confirmed,
            possible_gaps=possible,
            untestable_domains=untestable_domains,
            domain_z_scores=domain_z_scores,
            gap_summary=gap_summary,
            n_uncalibrated=n_uncalibrated,
        )


def portal_items_from_sqlite(db_path: str | Path) -> Dict[str, CalibratedItem]:
    """
    Read the quiz portal's questions (Prisma SQLite) with their 3PL parameters.

    Each item's `chapter` is set to its portal topic id, so per-topic mastery
    cuts and `topic_masteries` keys line up with the portal's topic UUIDs.
    Questions without parameters are skipped. Returns {} if the DB or the
    IRT columns are missing (older schema).
    """
    import sqlite3

    path = Path(db_path)
    if not path.exists():
        return {}
    con = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
    try:
        rows = con.execute(
            'SELECT q.id, z.topicId, q.irtA, q.irtB, q.irtC FROM "Question" q '
            'JOIN "Quiz" z ON z.id = q.quizId WHERE q.irtA IS NOT NULL AND q.irtB IS NOT NULL'
        ).fetchall()
    except sqlite3.Error as e:
        logger.warning("Could not read portal item parameters from %s: %s", path, e)
        return {}
    finally:
        con.close()
    return {
        qid: CalibratedItem(
            question_id=qid, a=float(a), b=float(b),
            c=float(c) if c is not None else DEFAULT_C_3PL,
            a_se=0.0, b_se=0.0, chapter=topic_id,
        )
        for qid, topic_id, a, b, c in rows
    }


def load_default_evaluator(
    extra_items: Optional[Mapping[str, Tuple[float, float, float]]] = None,
    use_cluster_priors: bool = False,
    portal_items: Optional[Mapping[str, CalibratedItem]] = None,
) -> AdaptiveServiceEvaluator:
    """Create an AdaptiveServiceEvaluator backed by `item_bank_chc_v1.json`.

    `portal_items` (see `portal_items_from_sqlite`) are the questions students
    actually take: they override same-id entries, get one mastery cut per
    portal topic, and define the overall mastery cut.

    Cluster priors remain disabled by default in production until measured
    numeric profile features replace self-reported learning preferences.
    """
    bank = AdaptiveItemBank.from_json(DEFAULT_CHC_BANK_PATH, extra_items=extra_items)
    if portal_items:
        bank._items.update(portal_items)
    priors = (
        load_cluster_priors(DEFAULT_CLUSTER_PRIORS_PATH)
        if use_cluster_priors and DEFAULT_CLUSTER_PRIORS_PATH.exists()
        else None
    )
    return AdaptiveServiceEvaluator(
        bank,
        cluster_priors=priors,
        overall_items=list(portal_items.values()) if portal_items else None,
    )
