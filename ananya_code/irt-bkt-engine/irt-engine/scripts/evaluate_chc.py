"""
evaluate_chc.py — Phase 3 evaluation runner (revised):
  1. 2x2 factorial design: {uncalibrated_prod, calibrated_2pl, calibrated_3pl, oracle_3pl}
     x {random_order, adaptive_cat} at k in {5, 10, 20, 50} items.
  2. Scale-aligned theta RMSE (aligning hat_theta to true_theta's mean/SD) + raw RMSE + r.
  3. Paired student-level bootstrap 95% CIs isolating parameter vs selection effects.
  4. Next-item prediction ROC-AUC, Log-Loss, and 10-bin ECE with cluster bootstrap CIs.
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
    align_theta_scale,
    binary_log_loss,
    cluster_bootstrap_ci,
    expected_calibration_error,
    next_item_predictions_for_student,
    paired_bootstrap_ci,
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


def _fmt(ci: Tuple[float, float, float]) -> str:
    return f"{ci[0]:.3f} [{ci[1]:.3f}, {ci[2]:.3f}]"


def _round_ci(ci: Tuple[float, float, float]) -> List[float]:
    return [round(ci[0], 4), round(ci[1], 4), round(ci[2], 4)]


def main() -> None:
    ds = load_chc_dataset(DB_CSV, skip_policy="wrong", require_clean_file=True)
    gt = load_chc_ground_truth(ITEM_GT_CSV, STUDENT_META_CSV)

    prod_bank: Dict[str, CalibratedItem] = {
        qid: CalibratedItem(qid, a=1.0, b=0.0, c=0.0, a_se=0.0, b_se=0.0)
        for qid in ds.question_ids
    }
    oracle_bank: Dict[str, CalibratedItem] = {
        qid: CalibratedItem(
            qid, a=gt.item_a[qid], b=gt.item_b[qid], c=gt.item_c[qid], a_se=0.0, b_se=0.0
        )
        for qid in ds.question_ids
    }

    rng = np.random.default_rng(42)
    perm = rng.permutation(ds.n_students)
    folds = np.array_split(perm, 5)

    # 2x2 factorial cells + 2PL & oracle references
    cells = (
        ("production_random", "prod", False),
        ("production_cat", "prod", True),
        ("calibrated_2pl_random", "2pl", False),
        ("calibrated_2pl_cat", "2pl", True),
        ("calibrated_3pl_random", "3pl", False),
        ("calibrated_3pl_cat", "3pl", True),
        ("oracle_3pl_cat", "oracle", True),
    )
    cat_preds: Dict[str, Dict[int, List[Tuple[int, float, float]]]] = {
        name: {k: [] for k in CAT_LENGTHS} for name, _, _ in cells
    }

    auc_models = ("production_fixed", "calibrated_2pl", "calibrated_3pl", "oracle_ceiling")
    auc_preds: Dict[str, Tuple[List[int], List[int], List[float]]] = {
        m: ([], [], []) for m in auc_models
    }

    for fold_idx in range(5):
        val_idx = folds[fold_idx]
        train_idx = np.concatenate([folds[j] for j in range(5) if j != fold_idx])
        train_ds = _subset_dataset(ds, train_idx)

        bank_2pl = fit_irt_mml(train_ds, c_fixed=0.0).as_dict()
        bank_3pl = fit_irt_mml(train_ds, c_fixed=0.25).as_dict()
        banks = {"prod": prod_bank, "2pl": bank_2pl, "3pl": bank_3pl, "oracle": oracle_bank}

        for stu_i in val_idx:
            row = ds.response_matrix[stu_i]
            sid = ds.student_ids[stu_i]
            t_true = gt.student_theta[sid]
            stu_seed = 1000 + int(stu_i)

            for k in CAT_LENGTHS:
                for name, b_key, adaptive in cells:
                    t_hat, _ = simulate_cat_for_student(
                        row,
                        ds.question_ids,
                        banks[b_key],
                        k_items=k,
                        adaptive=adaptive,
                        random_seed=None if adaptive else stu_seed,
                    )
                    cat_preds[name][k].append((int(stu_i), t_hat, t_true))

            for m_name, b_key in (
                ("production_fixed", "prod"),
                ("calibrated_2pl", "2pl"),
                ("calibrated_3pl", "3pl"),
            ):
                yt, yp = next_item_predictions_for_student(
                    row, ds.question_ids, banks[b_key], random_seed=stu_seed
                )
                auc_preds[m_name][0].extend([int(stu_i)] * len(yt))
                auc_preds[m_name][1].extend(yt)
                auc_preds[m_name][2].extend(yp)

            # Oracle ceiling in same random order
            order = list(range(len(ds.question_ids)))
            np.random.default_rng(stu_seed).shuffle(order)
            for j in order:
                if np.isnan(row[j]):
                    continue
                qid = ds.question_ids[j]
                p_orc = float(icc_3pl(t_true, gt.item_a[qid], gt.item_b[qid], gt.item_c[qid]))
                auc_preds["oracle_ceiling"][0].append(int(stu_i))
                auc_preds["oracle_ceiling"][1].append(int(row[j] == 1.0))
                auc_preds["oracle_ceiling"][2].append(p_orc)

    # Summarize 2x2 CAT with scale-aligned RMSE and paired bootstrap
    cat_summary: Dict[str, Dict[str, Dict[str, List[float]]]] = {}
    aligned_thetas: Dict[str, Dict[int, np.ndarray]] = {name: {} for name, _, _ in cells}
    true_thetas_sorted: Dict[int, np.ndarray] = {}

    print("\n=== Phase 3: 2x2 Factorial CAT Simulation (Scale-Aligned RMSE, Paired Bootstrap 95% CI) ===")
    for name, _, _ in cells:
        cat_summary[name] = {}
        print(f"\n[{name}]")
        for k in CAT_LENGTHS:
            entries = sorted(cat_preds[name][k], key=lambda x: x[0])
            t_hat = np.array([e[1] for e in entries])
            t_true = np.array([e[2] for e in entries])
            t_aligned = align_theta_scale(t_hat, t_true)
            aligned_thetas[name][k] = t_aligned
            true_thetas_sorted[k] = t_true

            n_stu = len(t_true)
            r_ci = paired_bootstrap_ci(n_stu, lambda idx: float(np.corrcoef(t_hat[idx], t_true[idx])[0, 1]))
            raw_rmse_ci = paired_bootstrap_ci(n_stu, lambda idx: float(np.sqrt(np.mean((t_hat[idx] - t_true[idx]) ** 2))))
            aln_rmse_ci = paired_bootstrap_ci(n_stu, lambda idx: float(np.sqrt(np.mean((t_aligned[idx] - t_true[idx]) ** 2))))

            cat_summary[name][str(k)] = {
                "r": _round_ci(r_ci),
                "raw_rmse": _round_ci(raw_rmse_ci),
                "aligned_rmse": _round_ci(aln_rmse_ci),
            }
            print(
                f"  k={k:2d}: r={_fmt(r_ci)} | aligned_RMSE={_fmt(aln_rmse_ci)} | raw_RMSE={_fmt(raw_rmse_ci)}"
            )

    # Paired effect decomposition: parameter effect vs selection effect
    effects_summary: Dict[str, Dict[str, List[float]]] = {}
    print("\n=== Paired Bootstrap Effect Decomposition (Delta Aligned RMSE = A - B; <0 means A is better) ===")
    for k in CAT_LENGTHS:
        t_true = true_thetas_sorted[k]
        n_stu = len(t_true)
        p_rand = aligned_thetas["production_random"][k]
        c3_rand = aligned_thetas["calibrated_3pl_random"][k]
        c3_cat = aligned_thetas["calibrated_3pl_cat"][k]

        d_param = paired_bootstrap_ci(
            n_stu,
            lambda idx: float(np.sqrt(np.mean((c3_rand[idx] - t_true[idx]) ** 2)) - np.sqrt(np.mean((p_rand[idx] - t_true[idx]) ** 2))),
        )
        d_select = paired_bootstrap_ci(
            n_stu,
            lambda idx: float(np.sqrt(np.mean((c3_cat[idx] - t_true[idx]) ** 2)) - np.sqrt(np.mean((c3_rand[idx] - t_true[idx]) ** 2))),
        )
        d_total = paired_bootstrap_ci(
            n_stu,
            lambda idx: float(np.sqrt(np.mean((c3_cat[idx] - t_true[idx]) ** 2)) - np.sqrt(np.mean((p_rand[idx] - t_true[idx]) ** 2))),
        )
        effects_summary[str(k)] = {
            "param_effect_3pl_rand_minus_prod_rand": _round_ci(d_param),
            "selection_effect_3pl_cat_minus_3pl_rand": _round_ci(d_select),
            "total_effect_3pl_cat_minus_prod_rand": _round_ci(d_total),
        }
        print(
            f"  k={k:2d}: param={_fmt(d_param)} | selection={_fmt(d_select)} | total={_fmt(d_total)}"
        )

    # Next-item AUC, Log-Loss, and ECE
    pred_summary: Dict[str, Dict[str, List[float]]] = {}
    print("\n=== Next-Item Prediction: ROC-AUC, Log-Loss, and 10-Bin ECE (Random Item Order) ===")
    for m_name in auc_models:
        sids, yt, yp = auc_preds[m_name]
        yt_arr = np.asarray(yt, dtype=np.int64)
        yp_arr = np.asarray(yp, dtype=np.float64)

        auc_ci = cluster_bootstrap_ci(sids, lambda idx: roc_auc_score_binary(yt_arr[idx], yp_arr[idx]))
        ll_ci = cluster_bootstrap_ci(sids, lambda idx: binary_log_loss(yt_arr[idx], yp_arr[idx]))
        ece_ci = cluster_bootstrap_ci(sids, lambda idx: expected_calibration_error(yt_arr[idx], yp_arr[idx]))

        pred_summary[m_name] = {
            "roc_auc": _round_ci(auc_ci),
            "log_loss": _round_ci(ll_ci),
            "ece_10bin": _round_ci(ece_ci),
        }
        print(
            f"  {m_name:18s}: AUC={_fmt(auc_ci)} | LogLoss={_fmt(ll_ci)} | ECE={_fmt(ece_ci)}"
        )

    OUT_REPORT.parent.mkdir(parents=True, exist_ok=True)
    OUT_REPORT.write_text(
        json.dumps(
            {
                "cat_2x2_simulation": cat_summary,
                "paired_effect_decomposition": effects_summary,
                "next_item_prediction": pred_summary,
            },
            indent=2,
        ),
        encoding="utf-8",
    )
    print(f"\nSaved revised Phase 3 report to: {OUT_REPORT}")


if __name__ == "__main__":
    main()
