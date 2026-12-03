"""
run_role3_gmm_rapid_guess.py — Role 3 (revised):
  - Quantile-initialized 2-component GMM with fallback when no distinct fast component exists.
  - Evaluates F1, Precision, Recall, ROC-AUC, and paired mastery-RMSE diff vs 1500ms cut.
  - Grid over rapid_rt_median_ms in {800, 1300, 2000} x rapid_guess_rate in {0.05, 0.15, 0.30}, 10 seeds each.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Dict, List

import numpy as np
from sklearn.metrics import f1_score, precision_score, recall_score, roc_auc_score
from sklearn.mixture import GaussianMixture

_BKT_ROOT = Path(__file__).resolve().parent.parent
_IRT_BKT_ROOT = _BKT_ROOT.parent
if str(_BKT_ROOT) not in sys.path:
    sys.path.insert(0, str(_BKT_ROOT))

from bkt.engine import BKTEngine
from bkt.parameters import BKTSkillParameters
from bkt.simulation import fit_bkt_em, simulate_longitudinal_cohort
from bkt.state import initial_state

BANK_PATH = _IRT_BKT_ROOT / "irt-engine" / "data" / "item_bank_chc_v1.json"
OUT_PATH = _IRT_BKT_ROOT / "irt-engine" / "data" / "role3_gmm_rapid_guess_report.json"

N_SEEDS = 10
RT_MEDIANS = (800.0, 1300.0, 2000.0)
RG_RATES = (0.05, 0.15, 0.30)


def main() -> None:
    bank_data = json.loads(BANK_PATH.read_text(encoding="utf-8"))["items"]
    items = [(it["question_id"], float(it["a"]), float(it["b"]), float(it["c"])) for it in bank_data]
    engine = BKTEngine()

    methods = ("never_rapid", "fixed_1500ms_cut", "nt10_pooled_cut", "gmm_soft_weighted")
    grid_report: Dict[str, Dict[str, object]] = {}

    for rt_med in RT_MEDIANS:
        for rate in RG_RATES:
            key = f"rt_{int(rt_med)}ms_rate_{int(rate*100)}pct"
            runs: Dict[str, Dict[str, List[float]]] = {
                m: {"rg_f1": [], "rg_precision": [], "rg_recall": [], "rg_auc": [], "mastery_rmse": []}
                for m in methods
            }

            for seed in range(N_SEEDS):
                seqs = simulate_longitudinal_cohort(
                    items=items,
                    n_students=300,
                    n_steps=15,
                    rapid_guess_rate=rate,
                    rapid_rt_median_ms=rt_med,
                    seed=seed,
                )
                train, test = seqs[:150], seqs[150:]

                tr_log_rt = np.array(
                    [np.log(s.response_time_ms) for seq in train for s in seq.steps],
                    dtype=np.float64,
                ).reshape(-1, 1)
                gmm = GaussianMixture(
                    n_components=2,
                    means_init=[[float(np.quantile(tr_log_rt, 0.05))], [float(np.median(tr_log_rt))]],
                    random_state=seed,
                ).fit(tr_log_rt)
                fast_comp = int(np.argmin(gmm.means_.ravel()))
                gmm_ok = bool(gmm.weights_[fast_comp] >= 0.02 and np.ptp(gmm.means_.ravel()) >= 0.5)

                nt10_ms = 0.10 * float(np.median([s.response_time_ms for seq in train for s in seq.steps]))
                em = fit_bkt_em([[1 if s.is_correct else 0 for s in seq.steps] for seq in train])
                params = BKTSkillParameters(
                    p_l0=em["p_l0"], p_t=em["p_t"], p_g=em["p_g"], p_s=em["p_s"], skill_id="s"
                )

                for m in methods:
                    true_m, pred_m, true_rg, pred_rg, scores = [], [], [], [], []
                    for seq in test:
                        state = initial_state(seq.student_id, "s", params.p_l0)
                        for step in seq.steps:
                            if m == "never_rapid":
                                pred_rg.append(0)
                                scores.append(0.0)
                                state = engine.update(state=state, params=params, is_correct=step.is_correct).new_state
                            elif m == "gmm_soft_weighted":
                                if gmm_ok:
                                    w = float(gmm.predict_proba([[np.log(step.response_time_ms)]])[0, fast_comp])
                                    pred_rg.append(int(w >= 0.5))
                                    scores.append(w)
                                    upd = engine.update(state=state, params=params, is_correct=step.is_correct)
                                    p_l_new = (1.0 - w) * upd.new_state.p_l + w * state.p_l
                                    state = initial_state(seq.student_id, "s", float(np.clip(p_l_new, 0.001, 0.999)))
                                else:
                                    is_rg_hat = step.response_time_ms < 1500
                                    pred_rg.append(int(is_rg_hat))
                                    scores.append(float(-step.response_time_ms))
                                    if not is_rg_hat:
                                        state = engine.update(state=state, params=params, is_correct=step.is_correct).new_state
                            elif m == "fixed_1500ms_cut":
                                is_rg_hat = step.response_time_ms < 1500
                                pred_rg.append(int(is_rg_hat))
                                scores.append(float(-step.response_time_ms))
                                if not is_rg_hat:
                                    state = engine.update(state=state, params=params, is_correct=step.is_correct).new_state
                            else:  # nt10_pooled_cut
                                is_rg_hat = step.response_time_ms < nt10_ms
                                pred_rg.append(int(is_rg_hat))
                                scores.append(float(-step.response_time_ms))
                                if not is_rg_hat:
                                    state = engine.update(state=state, params=params, is_correct=step.is_correct).new_state

                            true_m.append(step.true_mastered)
                            pred_m.append(state.p_l)
                            true_rg.append(int(step.is_rapid_guess))

                    runs[m]["rg_f1"].append(float(f1_score(true_rg, pred_rg, zero_division=0)))
                    runs[m]["rg_precision"].append(float(precision_score(true_rg, pred_rg, zero_division=0)))
                    runs[m]["rg_recall"].append(float(recall_score(true_rg, pred_rg, zero_division=0)))
                    runs[m]["rg_auc"].append(float(roc_auc_score(true_rg, scores)) if len(set(scores)) > 1 else 0.5)
                    runs[m]["mastery_rmse"].append(float(np.sqrt(np.mean((np.asarray(pred_m) - np.asarray(true_m)) ** 2))))

            base_rmse = np.asarray(runs["fixed_1500ms_cut"]["mastery_rmse"])
            cell_out: Dict[str, object] = {}
            for m in methods:
                d_rmse = np.asarray(runs[m]["mastery_rmse"]) - base_rmse
                cell_out[m] = {
                    k: round(float(np.mean(v)), 4) for k, v in runs[m].items()
                }
                cell_out[m]["delta_rmse_vs_1500ms"] = round(float(np.mean(d_rmse)), 4)  # type: ignore[index]
            grid_report[key] = cell_out
            print(
                f"{key:24s} | F1: 1500ms={cell_out['fixed_1500ms_cut']['rg_f1']:.3f} "
                f"NT10={cell_out['nt10_pooled_cut']['rg_f1']:.3f} "
                f"GMM={cell_out['gmm_soft_weighted']['rg_f1']:.3f} | "
                f"dRMSE(GMM-1500ms)={cell_out['gmm_soft_weighted']['delta_rmse_vs_1500ms']:+.4f}"
            )

    OUT_PATH.write_text(json.dumps({"n_seeds": N_SEEDS, "grid": grid_report}, indent=2), encoding="utf-8")
    print(f"\nSaved Role 3 report to: {OUT_PATH}")


if __name__ == "__main__":
    main()
