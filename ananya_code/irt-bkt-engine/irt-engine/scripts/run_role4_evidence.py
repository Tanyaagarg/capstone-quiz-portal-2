"""
run_role4_evidence.py — Role 4: Evidence for the report:
  1. KMeans segregation discrimination (a) vs MML 3PL (a) against ground truth.
  2. 1, 2, and 3-class mixture IRT BIC comparison on CHC (N=150, J=50).
"""

from __future__ import annotations

import json
import math
import sys
from pathlib import Path

import numpy as np
from sklearn.cluster import KMeans

_IRT_ROOT = Path(__file__).resolve().parent.parent
if str(_IRT_ROOT) not in sys.path:
    sys.path.insert(0, str(_IRT_ROOT))

from irt.calibration import fit_irt_mml, icc_3pl, load_item_bank, make_quadrature_grid
from irt.chc_dataset import CHCDataset, load_chc_dataset, load_chc_ground_truth

RESULTS_DIR = Path("/Users/ananya/Desktop/quiz-portal-results/results 2")
DB_CSV = RESULTS_DIR / "irt_dataset_from_db_20261121_162743.csv"
ITEM_GT_CSV = RESULTS_DIR / "irt_ground_truth_20261121_161959.csv"
STUDENT_META_CSV = RESULTS_DIR / "student_metadata_150students_final.csv"
OUT_PATH = _IRT_ROOT / "data" / "role4_evidence_report.json"


def _subset(ds: CHCDataset, idx: np.ndarray) -> CHCDataset:
    return CHCDataset(
        student_ids=tuple(ds.student_ids[i] for i in idx),
        student_synthetic_ids={ds.student_ids[i]: ds.student_synthetic_ids[ds.student_ids[i]] for i in idx},
        question_ids=ds.question_ids,
        question_chapters=ds.question_chapters,
        question_order=ds.question_order,
        response_matrix=ds.response_matrix[idx],
        skip_policy=ds.skip_policy,
        n_rows=int(len(idx) * ds.n_items),
        n_skipped=ds.n_skipped,
        source_path=ds.source_path,
    )


def main() -> None:
    ds = load_chc_dataset(DB_CSV, skip_policy="wrong", require_clean_file=True)
    gt = load_chc_ground_truth(ITEM_GT_CSV, STUDENT_META_CSV)
    bank = load_item_bank(_IRT_ROOT / "data" / "item_bank_chc_v1.json")

    # 1. KMeans segregation vs MML (a)
    total_scores = np.nanmean(ds.response_matrix, axis=1, keepdims=True)
    km = KMeans(n_clusters=2, n_init=20, random_state=42).fit(total_scores)
    c0_mean = float(np.mean(total_scores[km.labels_ == 0]))
    c1_mean = float(np.mean(total_scores[km.labels_ == 1]))
    strong_lbl = 0 if c0_mean >= c1_mean else 1

    seg_a = np.array([
        float(np.mean(ds.response_matrix[km.labels_ == strong_lbl, j]))
        - float(np.mean(ds.response_matrix[km.labels_ != strong_lbl, j]))
        for j in range(ds.n_items)
    ])
    mml_a = np.array([bank[q].a for q in ds.question_ids])
    true_a = np.array([gt.item_a[q] for q in ds.question_ids])

    r_seg = float(np.corrcoef(seg_a, true_a)[0, 1])
    r_mml = float(np.corrcoef(mml_a, true_a)[0, 1])

    # 2. 1, 2, 3-class mixture IRT BIC (splitting students by ability/score clusters)
    n_obs = ds.n_students * ds.n_items
    bics = {}
    for n_classes in (1, 2, 3):
        if n_classes == 1:
            fit = fit_irt_mml(ds, c_fixed=0.25)
            ll = fit.marginal_log_likelihood
            n_params = 2 * ds.n_items
        else:
            km_c = KMeans(n_clusters=n_classes, n_init=20, random_state=42).fit(total_scores)
            ll = 0.0
            for c_id in range(n_classes):
                idx = np.where(km_c.labels_ == c_id)[0]
                sub_ds = _subset(ds, idx)
                fit_c = fit_irt_mml(sub_ds, c_fixed=0.25)
                ll += fit_c.marginal_log_likelihood
            n_params = n_classes * 2 * ds.n_items + (n_classes - 1)
        bic = -2.0 * ll + n_params * math.log(n_obs)
        bics[f"{n_classes}_class"] = {
            "marginal_ll": round(ll, 2),
            "n_params": n_params,
            "bic": round(bic, 2),
        }

    report = {
        "a_recovery_r": {"kmeans_segregation": round(r_seg, 4), "mml_3pl": round(r_mml, 4)},
        "mixture_irt_bic": bics,
    }
    OUT_PATH.write_text(json.dumps(report, indent=2), encoding="utf-8")
    print(json.dumps(report, indent=2))


if __name__ == "__main__":
    main()
