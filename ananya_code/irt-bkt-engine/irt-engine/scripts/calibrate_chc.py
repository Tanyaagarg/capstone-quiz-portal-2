"""
calibrate_chc.py — Phase 1 calibration, 2PL vs 3PL held-out comparison,
and parameter-recovery report with bootstrap CIs on the 150-student CHC dataset.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Callable, Dict, List, Tuple

import numpy as np

# Ensure irt/ is importable when running as a script
_IRT_ROOT = Path(__file__).resolve().parent.parent
if str(_IRT_ROOT) not in sys.path:
    sys.path.insert(0, str(_IRT_ROOT))

from irt.calibration import (
    CalibrationResult,
    estimate_theta_eap,
    fit_irt_mml,
    heldout_log_likelihood,
    save_item_bank,
)
from irt.chc_dataset import (
    CHCDataset,
    load_chc_dataset,
    load_chc_ground_truth,
)
from irt.theta import AnswerRecord

RESULTS_DIR = Path("/Users/ananya/Desktop/quiz-portal-results/results 2")
DB_CSV = RESULTS_DIR / "irt_dataset_from_db_20261121_162743.csv"
ITEM_GT_CSV = RESULTS_DIR / "irt_ground_truth_20261121_161959.csv"
STUDENT_META_CSV = RESULTS_DIR / "student_metadata_150students_final.csv"
OUT_BANK = _IRT_ROOT / "data" / "item_bank_chc_v1.json"


def _subset_dataset(ds: CHCDataset, indices: np.ndarray) -> CHCDataset:
    return CHCDataset(
        student_ids=tuple(ds.student_ids[i] for i in indices),
        student_synthetic_ids={
            ds.student_ids[i]: ds.student_synthetic_ids[ds.student_ids[i]]
            for i in indices
        },
        question_ids=ds.question_ids,
        question_chapters=ds.question_chapters,
        question_order=ds.question_order,
        response_matrix=ds.response_matrix[indices],
        skip_policy=ds.skip_policy,
        n_rows=int(len(indices) * ds.n_items),
        n_skipped=ds.n_skipped,
        source_path=ds.source_path,
    )


def _bootstrap_ci(
    x: np.ndarray,
    y: np.ndarray,
    metric_fn: Callable[[np.ndarray, np.ndarray], float],
    n_boot: int = 1000,
    seed: int = 42,
) -> Tuple[float, float, float]:
    rng = np.random.default_rng(seed)
    point = float(metric_fn(x, y))
    n = len(x)
    vals = np.empty(n_boot, dtype=np.float64)
    for b in range(n_boot):
        idx = rng.integers(0, n, size=n)
        vals[b] = metric_fn(x[idx], y[idx])
    lo, hi = np.percentile(vals, [2.5, 97.5])
    return point, float(lo), float(hi)


def _pearson(x: np.ndarray, y: np.ndarray) -> float:
    return float(np.corrcoef(x, y)[0, 1])


def _rmse(x: np.ndarray, y: np.ndarray) -> float:
    return float(np.sqrt(np.mean((x - y) ** 2)))


def _bias(x: np.ndarray, y: np.ndarray) -> float:
    return float(np.mean(x - y))


def cross_val_2pl_vs_3pl(ds: CHCDataset, n_folds: int = 5, seed: int = 42) -> Dict[str, float]:
    rng = np.random.default_rng(seed)
    perm = rng.permutation(ds.n_students)
    folds = np.array_split(perm, n_folds)

    ll_2pl = 0.0
    ll_3pl = 0.0
    for k in range(n_folds):
        val_idx = folds[k]
        train_idx = np.concatenate([folds[j] for j in range(n_folds) if j != k])
        train_ds = _subset_dataset(ds, train_idx)
        val_ds = _subset_dataset(ds, val_idx)

        fit_2 = fit_irt_mml(train_ds, c_fixed=0.0)
        fit_3 = fit_irt_mml(train_ds, c_fixed=0.25)

        ll_2pl += heldout_log_likelihood(val_ds, fit_2.as_dict())
        ll_3pl += heldout_log_likelihood(val_ds, fit_3.as_dict())

    return {
        "heldout_ll_2pl": round(ll_2pl, 3),
        "heldout_ll_3pl": round(ll_3pl, 3),
        "delta_ll_3pl_minus_2pl": round(ll_3pl - ll_2pl, 3),
    }


def evaluate_recovery(ds: CHCDataset, fit: CalibrationResult) -> Dict[str, object]:
    gt = load_chc_ground_truth(ITEM_GT_CSV, STUDENT_META_CSV)
    by_q = fit.as_dict()

    a_est = np.array([by_q[q].a for q in ds.question_ids])
    a_true = np.array([gt.item_a[q] for q in ds.question_ids])
    b_est = np.array([by_q[q].b for q in ds.question_ids])
    b_true = np.array([gt.item_b[q] for q in ds.question_ids])

    theta_est = []
    theta_true = []
    for i, sid in enumerate(ds.student_ids):
        recs = [
            AnswerRecord(ds.question_ids[j], bool(ds.response_matrix[i, j] == 1.0))
            for j in range(ds.n_items)
            if not np.isnan(ds.response_matrix[i, j])
        ]
        eap, _, _ = estimate_theta_eap(recs, by_q)
        theta_est.append(eap.theta)
        theta_true.append(gt.student_theta[sid])

    theta_est_arr = np.array(theta_est)
    theta_true_arr = np.array(theta_true)

    return {
        "a_r": _bootstrap_ci(a_est, a_true, _pearson),
        "a_rmse": _bootstrap_ci(a_est, a_true, _rmse),
        "a_bias": _bootstrap_ci(a_est, a_true, _bias),
        "b_r": _bootstrap_ci(b_est, b_true, _pearson),
        "b_rmse": _bootstrap_ci(b_est, b_true, _rmse),
        "b_bias": _bootstrap_ci(b_est, b_true, _bias),
        "theta_r": _bootstrap_ci(theta_est_arr, theta_true_arr, _pearson),
        "theta_rmse": _bootstrap_ci(theta_est_arr, theta_true_arr, _rmse),
        "theta_bias": _bootstrap_ci(theta_est_arr, theta_true_arr, _bias),
    }


def main() -> None:
    ds_wrong = load_chc_dataset(DB_CSV, skip_policy="wrong", require_clean_file=True)
    ds_miss = load_chc_dataset(DB_CSV, skip_policy="missing", require_clean_file=True)

    print(
        f"Loaded {ds_wrong.n_students} students x {ds_wrong.n_items} items "
        f"({ds_wrong.n_rows} rows, {ds_wrong.n_skipped} skipped)"
    )

    fit_3pl_wrong = fit_irt_mml(ds_wrong, c_fixed=0.25)
    fit_2pl_wrong = fit_irt_mml(ds_wrong, c_fixed=0.0)
    fit_3pl_miss = fit_irt_mml(ds_miss, c_fixed=0.25)

    cv_res = cross_val_2pl_vs_3pl(ds_wrong)
    print("\n=== 5-Fold Held-Out Marginal Log-Likelihood (2PL vs 3PL) ===")
    print(json.dumps(cv_res, indent=2))

    rec_3pl_wrong = evaluate_recovery(ds_wrong, fit_3pl_wrong)
    rec_2pl_wrong = evaluate_recovery(ds_wrong, fit_2pl_wrong)
    rec_3pl_miss = evaluate_recovery(ds_miss, fit_3pl_miss)

    def fmt(ci: Tuple[float, float, float]) -> str:
        return f"{ci[0]:.3f} [{ci[1]:.3f}, {ci[2]:.3f}]"

    print("\n=== Parameter Recovery (Point [95% Bootstrap CI]) ===")
    for name, rec in [
        ("3PL (c=0.25, skip=wrong)", rec_3pl_wrong),
        ("2PL (c=0.00, skip=wrong)", rec_2pl_wrong),
        ("3PL (c=0.25, skip=missing)", rec_3pl_miss),
    ]:
        print(f"\n[{name}]")
        print(f"  a:     r={fmt(rec['a_r'])} | RMSE={fmt(rec['a_rmse'])} | bias={fmt(rec['a_bias'])}")
        print(f"  b:     r={fmt(rec['b_r'])} | RMSE={fmt(rec['b_rmse'])} | bias={fmt(rec['b_bias'])}")
        print(f"  theta: r={fmt(rec['theta_r'])} | RMSE={fmt(rec['theta_rmse'])} | bias={fmt(rec['theta_bias'])}")

    out_path = save_item_bank(
        fit_3pl_wrong,
        OUT_BANK,
        version="chc_v1",
        extra_metadata={
            "source_csv": DB_CSV.name,
            "cv_2pl_vs_3pl": cv_res,
            "recovery_3pl_wrong": {k: [round(v, 4) for v in ci] for k, ci in rec_3pl_wrong.items()},
        },
    )
    print(f"\nSaved calibrated item bank to: {out_path}")


if __name__ == "__main__":
    main()
