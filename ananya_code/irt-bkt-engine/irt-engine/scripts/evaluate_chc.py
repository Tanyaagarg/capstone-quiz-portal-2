"""
evaluate_chc.py — Phase 3 evaluation runner:
  1. 5-fold CV adaptive-test (CAT) simulation at k in {5, 10, 20, 50} items.
  2. 5-fold CV next-item prediction ROC-AUC with student-cluster bootstrap CIs.
  3. Exports `data/phase3_evaluation_report.json`.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Dict, List, Tuple

import numpy as np

_IRT_ROOT = Path(__file__).resolve().parent.parent
if str(_IRT_ROOT) not in sys.path:
    sys.path.insert(0, str(_IRT_ROOT))

from irt.calibration import CalibratedItem, fit_irt_mml, icc_3pl
from irt.chc_dataset import CHCDataset, load_chc_dataset, load_chc_ground_truth
from irt.evaluation import (
    cluster_bootstrap_ci,
    next_item_predictions_for_student,
    roc_auc_score_binary,
    simulate_cat_for_student,
)

RESULTS_DIR = Path("/Users/ananya/Desktop/quiz-portal-results/results 2")
DB_CSV = RESULTS_DIR / "irt_dataset_from_db_20261121_162743.csv"
ITEM_GT_CSV = RESULTS_DIR / "irt_ground_truth_20261121_161959.csv"
STUDENT_META_CSV = RESULTS_DIR / "student_metadata_150students_final.csv"
OUT_REPORT = _IRT_ROOT / "data" / "phase3_evaluation_report.json"

CAT_LENGTHS = (5, 10, 20, 50)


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


def _bootstrap_metric(
    x: np.ndarray,
    y: np.ndarray,
    fn,
    n_boot: int = 1000,
    seed: int = 42,
) -> List[float]:
    rng = np.random.default_rng(seed)
    pt = float(fn(x, y))
    n = len(x)
    vals = np.array([fn(x[idx], y[idx]) for idx in (rng.integers(0, n, size=n) for _ in range(n_boot))])
    lo, hi = np.percentile(vals, [2.5, 97.5])
    return [round(pt, 4), round(float(lo), 4), round(float(hi), 4)]


def main() -> None:
    ds = load_chc_dataset(DB_CSV, skip_policy="wrong", require_clean_file=True)
    gt = load_chc_ground_truth(ITEM_GT_CSV, STUDENT_META_CSV)

    prod_bank: Dict[str, CalibratedItem] = {
        qid: CalibratedItem(qid, a=1.0, b=0.0, c=0.0, a_se=0.0, b_se=0.0)
        for qid in ds.question_ids
    }
    oracle_bank: Dict[str, CalibratedItem] = {
        qid: CalibratedItem(
            qid,
            a=gt.item_a[qid],
            b=gt.item_b[qid],
            c=gt.item_c[qid],
            a_se=0.0,
            b_se=0.0,
        )
        for qid in ds.question_ids
    }

    rng = np.random.default_rng(42)
    perm = rng.permutation(ds.n_students)
    folds = np.array_split(perm, 5)

    # Storage for out-of-fold predictions
    cat_preds: Dict[str, Dict[int, List[Tuple[int, float, float, float]]]] = {
        m: {k: [] for k in CAT_LENGTHS}
        for m in ("production_fixed", "calibrated_2pl_cat", "calibrated_3pl_cat", "oracle_3pl_cat")
    }
    auc_preds: Dict[str, Tuple[List[int], List[int], List[float]]] = {
        m: ([], [], [])
        for m in ("production_fixed", "calibrated_2pl", "calibrated_3pl", "oracle_ceiling")
    }

    for fold_idx in range(5):
        val_idx = folds[fold_idx]
        train_idx = np.concatenate([folds[j] for j in range(5) if j != fold_idx])
        train_ds = _subset_dataset(ds, train_idx)

        bank_2pl = fit_irt_mml(train_ds, c_fixed=0.0).as_dict()
        bank_3pl = fit_irt_mml(train_ds, c_fixed=0.25).as_dict()

        for stu_i in val_idx:
            row = ds.response_matrix[stu_i]
            sid = ds.student_ids[stu_i]
            t_true = gt.student_theta[sid]

            # CAT at k = 5, 10, 20, 50
            for k in CAT_LENGTHS:
                for model_name, bank, adaptive in (
                    ("production_fixed", prod_bank, False),
                    ("calibrated_2pl_cat", bank_2pl, True),
                    ("calibrated_3pl_cat", bank_3pl, True),
                    ("oracle_3pl_cat", oracle_bank, True),
                ):
                    t_hat, se_hat = simulate_cat_for_student(
                        row, ds.question_ids, bank, k_items=k, adaptive=adaptive
                    )
                    cat_preds[model_name][k].append((int(stu_i), t_hat, se_hat, t_true))

            # Next-item prediction AUC
            for model_name, bank in (
                ("production_fixed", prod_bank),
                ("calibrated_2pl", bank_2pl),
                ("calibrated_3pl", bank_3pl),
            ):
                yt, yp = next_item_predictions_for_student(row, ds.question_ids, bank)
                auc_preds[model_name][0].extend([int(stu_i)] * len(yt))
                auc_preds[model_name][1].extend(yt)
                auc_preds[model_name][2].extend(yp)

            # Oracle ceiling: true theta + true item params
            for j, qid in enumerate(ds.question_ids):
                if np.isnan(row[j]):
                    continue
                p_orc = float(icc_3pl(t_true, gt.item_a[qid], gt.item_b[qid], gt.item_c[qid]))
                auc_preds["oracle_ceiling"][0].append(int(stu_i))
                auc_preds["oracle_ceiling"][1].append(int(row[j] == 1.0))
                auc_preds["oracle_ceiling"][2].append(p_orc)

    # Summarize CAT
    cat_summary: Dict[str, Dict[str, Dict[str, List[float] | float]]] = {}
    print("\n=== Phase 3: Adaptive-Test (CAT) Simulation (5-Fold Out-of-Fold, 95% Bootstrap CI) ===")
    for model_name, by_k in cat_preds.items():
        cat_summary[model_name] = {}
        print(f"\n[{model_name}]")
        for k in CAT_LENGTHS:
            entries = sorted(by_k[k], key=lambda x: x[0])
            t_hat = np.array([e[1] for e in entries])
            se_hat = np.array([e[2] for e in entries])
            t_true = np.array([e[3] for e in entries])

            r_ci = _bootstrap_metric(t_hat, t_true, lambda a, b: float(np.corrcoef(a, b)[0, 1]))
            rmse_ci = _bootstrap_metric(t_hat, t_true, lambda a, b: float(np.sqrt(np.mean((a - b) ** 2))))
            mean_se = round(float(np.mean(se_hat)), 4)

            cat_summary[model_name][str(k)] = {
                "r": r_ci,
                "rmse": rmse_ci,
                "mean_se": mean_se,
            }
            print(
                f"  k={k:2d}: r={r_ci[0]:.3f} [{r_ci[1]:.3f}, {r_ci[2]:.3f}] | "
                f"RMSE={rmse_ci[0]:.3f} [{rmse_ci[1]:.3f}, {rmse_ci[2]:.3f}] | mean_SE={mean_se:.3f}"
            )

    # Summarize AUC
    auc_summary: Dict[str, List[float]] = {}
    print("\n=== Phase 3: Next-Item Prediction ROC-AUC (5-Fold CV, Student-Cluster Bootstrap CI) ===")
    for model_name, (sids, yt, yp) in auc_preds.items():
        yt_arr = np.asarray(yt, dtype=np.int64)
        yp_arr = np.asarray(yp, dtype=np.float64)
        pt, lo, hi = cluster_bootstrap_ci(
            sids,
            lambda idx: roc_auc_score_binary(yt_arr[idx], yp_arr[idx]),
            n_boot=1000,
            seed=42,
        )
        auc_summary[model_name] = [round(pt, 4), round(lo, 4), round(hi, 4)]
        print(f"  {model_name:20s}: AUC={pt:.4f} [{lo:.4f}, {hi:.4f}]")

    OUT_REPORT.parent.mkdir(parents=True, exist_ok=True)
    OUT_REPORT.write_text(
        json.dumps({"cat_simulation": cat_summary, "next_item_auc": auc_summary}, indent=2),
        encoding="utf-8",
    )
    print(f"\nSaved Phase 3 evaluation report to: {OUT_REPORT}")


if __name__ == "__main__":
    main()
