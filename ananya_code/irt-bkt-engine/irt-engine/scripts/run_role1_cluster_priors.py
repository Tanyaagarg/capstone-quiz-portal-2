"""
run_role1_cluster_priors.py — Role 1 (revised):
  - Evaluates starting-theta priors across 4 feature-theta correlations rho in {0.0, 0.3, 0.5, 0.7}.
  - 5-fold CV (fitting KMeans / LinearRegression on training students' EAP theta only).
  - Compares N(0,1) baseline vs hard KMeans vs soft KMeans vs Linear Regression at k=5 and k=10.
  - Exports `irt-engine/data/role1_cluster_priors_report.json`.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Dict, List, Tuple

import numpy as np
from sklearn.linear_model import Ridge

_IRT_ROOT = Path(__file__).resolve().parent.parent
if str(_IRT_ROOT) not in sys.path:
    sys.path.insert(0, str(_IRT_ROOT))

from irt.calibration import CalibratedItem, estimate_theta_eap, load_item_bank
from irt.chc_dataset import load_chc_dataset, load_chc_ground_truth
from irt.cluster_priors import ClusterPriorsModel, fit_cluster_priors
from irt.evaluation import fisher_information_3pl, paired_bootstrap_ci
from irt.theta import AnswerRecord

RESULTS_DIR = Path("/Users/ananya/Desktop/quiz-portal-results/results 2")
DB_CSV = RESULTS_DIR / "irt_dataset_from_db_20261121_162743.csv"
ITEM_GT_CSV = RESULTS_DIR / "irt_ground_truth_20261121_161959.csv"
STUDENT_META_CSV = RESULTS_DIR / "student_metadata_150students_final.csv"
BANK_PATH = _IRT_ROOT / "data" / "item_bank_chc_v1.json"
OUT_PATH = _IRT_ROOT / "data" / "role1_cluster_priors_report.json"

RHOS = (0.0, 0.3, 0.5, 0.7)


def _cat_with_prior(
    row: np.ndarray,
    question_ids: Tuple[str, ...],
    bank: Dict[str, CalibratedItem],
    k_items: int,
    prior_mean: float,
    prior_sd: float,
) -> float:
    remaining = [j for j in range(len(question_ids)) if not np.isnan(row[j])]
    recs: List[AnswerRecord] = []
    tc = prior_mean
    for _ in range(min(k_items, len(remaining))):
        bj = max(
            remaining,
            key=lambda j: fisher_information_3pl(
                tc, bank[question_ids[j]].a, bank[question_ids[j]].b, bank[question_ids[j]].c
            ),
        )
        remaining.remove(bj)
        recs.append(AnswerRecord(question_ids[bj], bool(row[bj] == 1.0)))
        tc = estimate_theta_eap(recs, bank, prior_mean=prior_mean, prior_sd=prior_sd)[0].theta
    return tc


def _hard_predict(model: ClusterPriorsModel, feat: np.ndarray) -> Tuple[float, float]:
    mean = np.asarray(model.scaler_mean)
    scale = np.asarray(model.scaler_scale)
    xs = (feat - mean) / np.where(scale > 1e-12, scale, 1.0)
    best = min(model.clusters, key=lambda c: float(np.sum((xs - np.asarray(c.centroid_scaled)) ** 2)))
    return best.mu, max(0.6, (best.sd ** 2 + 0.3 ** 2) ** 0.5)


def main() -> None:
    ds = load_chc_dataset(DB_CSV, skip_policy="wrong", require_clean_file=True)
    gt = load_chc_ground_truth(ITEM_GT_CSV, STUDENT_META_CSV)
    bank = load_item_bank(BANK_PATH)

    eap_thetas = np.array([
        estimate_theta_eap(
            [AnswerRecord(ds.question_ids[j], bool(ds.response_matrix[i, j] == 1.0)) for j in range(ds.n_items)],
            bank,
        )[0].theta
        for i in range(ds.n_students)
    ])
    true_thetas = np.array([gt.student_theta[sid] for sid in ds.student_ids])
    feat_names = ("iqScore", "workingMemory", "processingSpeed", "readingSpeed")

    rng = np.random.default_rng(42)
    z_theta = (true_thetas - np.mean(true_thetas)) / np.std(true_thetas)
    noise = rng.normal(0.0, 1.0, size=(ds.n_students, 4))

    perm = rng.permutation(ds.n_students)
    folds = np.array_split(perm, 5)

    report: Dict[str, object] = {}

    for rho in RHOS:
        # Construct 4 features with controlled correlation rho to true_thetas
        # For 4 noisy copies with individual corr r_ind, composite R^2 = 4*r^2 / (1 + 3*r^2)
        # Simpler: X = rho * z_theta[:, None] + sqrt(1 - rho^2) * shared_or_ind_noise
        X_std = rho * z_theta[:, None] + np.sqrt(max(0.0, 1.0 - rho ** 2)) * noise
        X_prof = np.column_stack([
            100.0 + 15.0 * X_std[:, 0],
            50.0 + 10.0 * X_std[:, 1],
            50.0 + 10.0 * X_std[:, 2],
            50.0 + 10.0 * X_std[:, 3],
        ])

        methods = ("baseline_n01", "hard_kmeans", "soft_kmeans", "linear_regression")
        errs: Dict[int, Dict[str, List[Tuple[int, float]]]] = {
            k: {m: [] for m in methods} for k in (5, 10)
        }

        for f_idx in range(5):
            val_idx = folds[f_idx]
            tr_idx = np.concatenate([folds[j] for j in range(5) if j != f_idx])

            km_model = fit_cluster_priors(X_prof[tr_idx], eap_thetas[tr_idx], feat_names, n_boot=30, seed=42 + f_idx)
            reg = Ridge(alpha=10.0).fit(X_prof[tr_idx], eap_thetas[tr_idx])
            reg_resid_sd = max(0.6, float(np.std(eap_thetas[tr_idx] - reg.predict(X_prof[tr_idx]))))

            for i in val_idx:
                row = ds.response_matrix[i]
                mu_hard, sd_hard = _hard_predict(km_model, X_prof[i])
                _, mu_soft, sd_soft = km_model.predict_prior(X_prof[i])
                mu_reg = float(reg.predict(X_prof[i : i + 1])[0])

                for k in (5, 10):
                    for m_name, pm, psd in (
                        ("baseline_n01", 0.0, 1.0),
                        ("hard_kmeans", mu_hard, sd_hard),
                        ("soft_kmeans", mu_soft, sd_soft),
                        ("linear_regression", mu_reg, reg_resid_sd),
                    ):
                        t_hat = _cat_with_prior(row, ds.question_ids, bank, k, pm, psd)
                        errs[k][m_name].append((int(i), t_hat - true_thetas[i]))

        rho_res: Dict[str, object] = {}
        for k in (5, 10):
            e_base = np.array([x[1] for x in sorted(errs[k]["baseline_n01"])])
            k_res: Dict[str, object] = {
                "baseline_rmse": round(float(np.sqrt(np.mean(e_base ** 2))), 4)
            }
            for m in ("hard_kmeans", "soft_kmeans", "linear_regression"):
                e_m = np.array([x[1] for x in sorted(errs[k][m])])
                gain_ci = paired_bootstrap_ci(
                    len(e_base),
                    lambda idx: float(np.sqrt(np.mean(e_base[idx] ** 2)) - np.sqrt(np.mean(e_m[idx] ** 2))),
                )
                k_res[m] = {
                    "rmse": round(float(np.sqrt(np.mean(e_m ** 2))), 4),
                    "gain_vs_n01": [round(gain_ci[0], 4), round(gain_ci[1], 4), round(gain_ci[2], 4)],
                    "ci_above_zero": bool(gain_ci[1] > 0),
                }
            rho_res[f"k_{k}"] = k_res
        report[f"rho_{rho:.1f}"] = rho_res
        k5 = rho_res["k_5"]
        print(
            f"rho={rho:.1f} | k=5 gain: hard={k5['hard_kmeans']['gain_vs_n01']} "
            f"soft={k5['soft_kmeans']['gain_vs_n01']} reg={k5['linear_regression']['gain_vs_n01']}"
        )

    OUT_PATH.write_text(json.dumps(report, indent=2), encoding="utf-8")
    print(f"\nSaved Role 1 report to: {OUT_PATH}")


if __name__ == "__main__":
    main()
