"""Unit tests for Phase 3 evaluation module (CAT simulation, ROC-AUC, cluster bootstrap)."""

from __future__ import annotations

import numpy as np
import pytest

from irt.calibration import CalibratedItem
from irt.evaluation import (
    align_theta_scale,
    binary_log_loss,
    cluster_bootstrap_ci,
    expected_calibration_error,
    fisher_information_3pl,
    next_item_predictions_for_student,
    paired_bootstrap_ci,
    roc_auc_score_binary,
    simulate_cat_for_student,
)


def test_fisher_information_3pl_peaks_above_b_and_positive() -> None:
    info_at_b = fisher_information_3pl(theta=0.0, a=1.5, b=0.0, c=0.25)
    info_far = fisher_information_3pl(theta=-3.5, a=1.5, b=0.0, c=0.25)
    assert info_at_b > 0.0
    assert info_at_b > info_far


def test_roc_auc_score_binary_exact_and_ties() -> None:
    y = np.array([0, 0, 1, 1])
    perfect = np.array([0.1, 0.2, 0.8, 0.9])
    inverse = np.array([0.9, 0.8, 0.2, 0.1])
    tied = np.array([0.5, 0.5, 0.5, 0.5])

    assert roc_auc_score_binary(y, perfect) == pytest.approx(1.0)
    assert roc_auc_score_binary(y, inverse) == pytest.approx(0.0)
    assert roc_auc_score_binary(y, tied) == pytest.approx(0.5)


def test_cluster_bootstrap_ci_bounds() -> None:
    sids = [0, 0, 1, 1, 2, 2, 3, 3]
    y = np.array([0, 1, 0, 1, 0, 1, 0, 1])
    p = np.array([0.1, 0.9, 0.2, 0.8, 0.3, 0.7, 0.4, 0.6])
    pt, lo, hi = cluster_bootstrap_ci(
        sids, lambda idx: roc_auc_score_binary(y[idx], p[idx]), n_boot=50, seed=7
    )
    assert lo <= pt <= hi
    assert pt == pytest.approx(1.0)


def test_simulate_cat_and_next_item_predictions() -> None:
    qids = ["q1", "q2", "q3", "q4", "q5"]
    bank = {
        "q1": CalibratedItem("q1", a=1.2, b=-1.5, c=0.25, a_se=0.1, b_se=0.1),
        "q2": CalibratedItem("q2", a=1.4, b=-0.5, c=0.25, a_se=0.1, b_se=0.1),
        "q3": CalibratedItem("q3", a=1.8, b=0.0, c=0.25, a_se=0.1, b_se=0.1),
        "q4": CalibratedItem("q4", a=1.5, b=0.5, c=0.25, a_se=0.1, b_se=0.1),
        "q5": CalibratedItem("q5", a=1.1, b=1.5, c=0.25, a_se=0.1, b_se=0.1),
    }
    row = np.array([1.0, 1.0, 1.0, 0.0, np.nan])

    t_cat, se_cat = simulate_cat_for_student(row, qids, bank, k_items=3, adaptive=True)
    t_fix, se_fix = simulate_cat_for_student(row, qids, bank, k_items=3, adaptive=False)
    assert np.isfinite(t_cat) and se_cat > 0
    assert np.isfinite(t_fix) and se_fix > 0

    yt, yp = next_item_predictions_for_student(row, qids, bank, random_seed=42)
    assert len(yt) == 4
    assert len(yp) == 4
    assert all(0.0 < p < 1.0 for p in yp)


def test_log_loss_ece_align_scale_and_paired_bootstrap() -> None:
    y = np.array([0, 0, 1, 1])
    p = np.array([0.1, 0.2, 0.8, 0.9])
    assert binary_log_loss(y, p) < 0.25
    assert expected_calibration_error(y, p, n_bins=2) == pytest.approx(0.15)

    ref = np.array([-1.0, 0.0, 1.0])
    hat = np.array([-2.0, 0.0, 2.0])
    aligned = align_theta_scale(hat, ref)
    assert np.allclose(aligned, ref)

    ci = paired_bootstrap_ci(4, lambda idx: float(np.mean(p[idx])), n_boot=50, seed=7)
    assert ci[1] <= ci[0] <= ci[2]
