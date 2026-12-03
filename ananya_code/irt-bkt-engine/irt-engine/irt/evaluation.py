"""
evaluation.py — Phase 3: Adaptive-test (CAT) simulation and next-item
prediction AUC evaluation with student-level bootstrap CIs.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Callable, Dict, List, Mapping, Sequence, Tuple

import numpy as np

from .calibration import (
    CalibratedItem,
    estimate_theta_eap,
    fit_irt_mml,
    icc_3pl,
)
from .chc_dataset import CHCDataset
from .theta import AnswerRecord


def fisher_information_3pl(theta: float, a: float, b: float, c: float) -> float:
    """3PL item Fisher information at ability theta."""
    z = max(-35.0, min(35.0, a * (theta - b)))
    q_sig = 1.0 / (1.0 + math.exp(-z))
    p = c + (1.0 - c) * q_sig
    p = max(1e-12, min(1.0 - 1e-12, p))
    # I(theta) = a^2 * ((p - c) / (1 - c))^2 * (1 - p) / p
    num = ((p - c) / (1.0 - c)) ** 2 * (1.0 - p)
    return (a ** 2) * (num / p)


def roc_auc_score_binary(y_true: np.ndarray, y_score: np.ndarray) -> float:
    """Exact ROC-AUC via rank statistic (handles ties via average rank)."""
    y_true = np.asarray(y_true, dtype=np.int64)
    y_score = np.asarray(y_score, dtype=np.float64)
    n_pos = int(np.sum(y_true == 1))
    n_neg = int(np.sum(y_true == 0))
    if n_pos == 0 or n_neg == 0:
        raise ValueError("ROC-AUC requires both positive and negative labels")

    order = np.argsort(y_score, kind="mergesort")
    sorted_scores = y_score[order]
    ranks = np.empty_like(sorted_scores, dtype=np.float64)

    i = 0
    n = len(sorted_scores)
    while i < n:
        j = i + 1
        while j < n and sorted_scores[j] == sorted_scores[i]:
            j += 1
        avg_rank = 0.5 * (i + 1 + j)
        ranks[i:j] = avg_rank
        i = j

    pos_ranks_sum = float(np.sum(ranks[y_true[order] == 1]))
    return (pos_ranks_sum - n_pos * (n_pos + 1) / 2.0) / (n_pos * n_neg)


def binary_log_loss(y_true: np.ndarray, y_prob: np.ndarray, eps: float = 1e-12) -> float:
    """Mean binary cross-entropy (log-loss)."""
    y = np.asarray(y_true, dtype=np.float64)
    p = np.clip(np.asarray(y_prob, dtype=np.float64), eps, 1.0 - eps)
    return float(-np.mean(y * np.log(p) + (1.0 - y) * np.log(1.0 - p)))


def expected_calibration_error(
    y_true: np.ndarray,
    y_prob: np.ndarray,
    n_bins: int = 10,
) -> float:
    """10-bin Expected Calibration Error (ECE)."""
    y = np.asarray(y_true, dtype=np.float64)
    p = np.asarray(y_prob, dtype=np.float64)
    edges = np.linspace(0.0, 1.0, n_bins + 1)
    ece = 0.0
    n = len(y)
    if n == 0:
        return 0.0
    for b in range(n_bins):
        if b == n_bins - 1:
            mask = (p >= edges[b]) & (p <= edges[b + 1])
        else:
            mask = (p >= edges[b]) & (p < edges[b + 1])
        cnt = int(np.sum(mask))
        if cnt > 0:
            ece += (cnt / n) * abs(float(np.mean(y[mask])) - float(np.mean(p[mask])))
    return float(ece)


def align_theta_scale(
    theta_hat: np.ndarray,
    theta_ref: np.ndarray,
) -> np.ndarray:
    """Linearly align theta_hat to theta_ref's mean and SD (eliminates arbitrary scale)."""
    hat = np.asarray(theta_hat, dtype=np.float64)
    ref = np.asarray(theta_ref, dtype=np.float64)
    sd_hat = float(np.std(hat))
    sd_ref = float(np.std(ref))
    if sd_hat < 1e-12:
        return np.full_like(hat, float(np.mean(ref)))
    return float(np.mean(ref)) + (sd_ref / sd_hat) * (hat - float(np.mean(hat)))


def paired_bootstrap_ci(
    n_items_or_students: int,
    metric_fn: Callable[[np.ndarray], float],
    n_boot: int = 1000,
    seed: int = 42,
) -> Tuple[float, float, float]:
    """Paired student-level bootstrap 95% CI for any indexable metric."""
    rng = np.random.default_rng(seed)
    all_idx = np.arange(n_items_or_students)
    point = float(metric_fn(all_idx))
    vals = np.empty(n_boot, dtype=np.float64)
    for b in range(n_boot):
        idx = rng.integers(0, n_items_or_students, size=n_items_or_students)
        vals[b] = metric_fn(idx)
    lo, hi = np.percentile(vals, [2.5, 97.5])
    return point, float(lo), float(hi)


def cluster_bootstrap_ci(
    student_ids: Sequence[int],
    metric_fn: Callable[[np.ndarray], float],
    n_boot: int = 1000,
    seed: int = 42,
) -> Tuple[float, float, float]:
    """Student-level cluster bootstrap 95% CI."""
    unique_students = np.unique(np.asarray(student_ids))
    n_stu = len(unique_students)
    all_idx = np.arange(len(student_ids))
    point = float(metric_fn(all_idx))

    stu_to_rows: Dict[int, np.ndarray] = {
        int(s): np.where(np.asarray(student_ids) == s)[0] for s in unique_students
    }

    rng = np.random.default_rng(seed)
    vals = np.empty(n_boot, dtype=np.float64)
    for b in range(n_boot):
        sampled_stu = rng.integers(0, n_stu, size=n_stu)
        idx = np.concatenate([stu_to_rows[int(unique_students[s])] for s in sampled_stu])
        vals[b] = metric_fn(idx)

    lo, hi = np.percentile(vals, [2.5, 97.5])
    return point, float(lo), float(hi)


def simulate_cat_for_student(
    responses_row: np.ndarray,
    question_ids: Sequence[str],
    item_params: Mapping[str, CalibratedItem],
    k_items: int,
    adaptive: bool = True,
    random_seed: int | None = None,
) -> Tuple[float, float]:
    """Simulate a k-item test on one student's observed responses.

    Parameters
    ----------
    adaptive:
        If True, selects the next unanswered item maximizing 3PL Fisher
        information at current EAP theta. If False, administers items in
        a random order (when `random_seed` is provided) or fixed order.
    """
    available = [
        j for j in range(len(question_ids)) if not np.isnan(responses_row[j])
    ]
    k_target = min(k_items, len(available))
    if k_target == 0:
        return 0.0, 1.0

    selected_recs: List[AnswerRecord] = []
    theta_curr = 0.0
    se_curr = 1.0

    if not adaptive:
        order = list(available)
        if random_seed is not None:
            rng = np.random.default_rng(random_seed)
            rng.shuffle(order)
        for j in order[:k_target]:
            qid = question_ids[j]
            selected_recs.append(AnswerRecord(qid, bool(responses_row[j] == 1.0)))
        eap, _, _ = estimate_theta_eap(selected_recs, item_params)
        return eap.theta, eap.standard_error

    remaining = list(available)
    for _ in range(k_target):
        best_j = max(
            remaining,
            key=lambda j: fisher_information_3pl(
                theta_curr,
                item_params[question_ids[j]].a,
                item_params[question_ids[j]].b,
                item_params[question_ids[j]].c,
            ),
        )
        remaining.remove(best_j)
        qid = question_ids[best_j]
        selected_recs.append(AnswerRecord(qid, bool(responses_row[best_j] == 1.0)))
        eap, _, _ = estimate_theta_eap(selected_recs, item_params)
        theta_curr = eap.theta
        se_curr = eap.standard_error

    return theta_curr, se_curr


def next_item_predictions_for_student(
    responses_row: np.ndarray,
    question_ids: Sequence[str],
    item_params: Mapping[str, CalibratedItem],
    random_seed: int | None = None,
) -> Tuple[List[int], List[float]]:
    """Sequential next-item predictions p_hat(u_j = 1 | u_{1..j-1}) for one student."""
    y_true: List[int] = []
    y_prob: List[float] = []
    history: List[AnswerRecord] = []
    theta_curr = 0.0

    indices = list(range(len(question_ids)))
    if random_seed is not None:
        np.random.default_rng(random_seed).shuffle(indices)

    for j in indices:
        qid = question_ids[j]
        val = responses_row[j]
        if np.isnan(val):
            continue
        p = item_params[qid]
        prob = float(icc_3pl(theta_curr, p.a, p.b, p.c))
        y_true.append(int(val == 1.0))
        y_prob.append(prob)

        history.append(AnswerRecord(qid, bool(val == 1.0)))
        eap, _, _ = estimate_theta_eap(history, item_params)
        theta_curr = eap.theta

    return y_true, y_prob
