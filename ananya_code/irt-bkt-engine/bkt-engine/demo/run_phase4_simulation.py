"""
run_phase4_simulation.py — Phase 4 simulation study (10-seed, revised):
  1. Uses calibrated CHC items from `item_bank_chc_v1.json`.
  2. Runs 10 independent seeds; each seed splits 300 students 50/50 into
     train (EM fit) and held-out test (online tracking).
  3. Gives ALL three models the SAME EM-fitted (P_T, P_G, P_S).
  4. Uses non-circular overlapping log-normal response times and real
     diagnostic n_attempted=3 so theta_se affects Beta-Bernoulli seeding.
  5. Reports mean +/- SD across 10 seeds to `phase4_simulation_report.json`.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Dict, List

import numpy as np

_BKT_ROOT = Path(__file__).resolve().parent.parent
_IRT_BKT_ROOT = _BKT_ROOT.parent
if str(_BKT_ROOT) not in sys.path:
    sys.path.insert(0, str(_BKT_ROOT))

from bkt.simulation import (
    evaluate_bkt_variants,
    fit_bkt_em,
    simulate_longitudinal_cohort,
)

BANK_PATH = _IRT_BKT_ROOT / "irt-engine" / "data" / "item_bank_chc_v1.json"
OUT_PATH = _IRT_BKT_ROOT / "irt-engine" / "data" / "phase4_simulation_report.json"

N_SEEDS = 10


def _agg(vals: List[float]) -> Dict[str, float]:
    arr = np.asarray(vals, dtype=np.float64)
    return {
        "mean": round(float(np.mean(arr)), 4),
        "sd": round(float(np.std(arr, ddof=1)), 4),
    }


def main() -> None:
    bank_data = json.loads(BANK_PATH.read_text(encoding="utf-8"))["items"]
    items = [
        (it["question_id"], float(it["a"]), float(it["b"]), float(it["c"]))
        for it in bank_data
    ]

    p_t_true = 0.20
    p_s_true = 0.10
    c_guess = 0.25
    rapid_guess_rate = 0.15

    em_raw_runs: Dict[str, List[float]] = {k: [] for k in ("p_l0", "p_t", "p_g", "p_s")}
    em_filt_runs: Dict[str, List[float]] = {k: [] for k in ("p_l0", "p_t", "p_g", "p_s")}

    models = ("standard_bkt", "irt_seeded_3pl_bkt", "effort_moderated_irt_3pl_bkt")
    metrics = ("mastery_rmse", "mastery_r", "mastery_acc_05", "next_obs_brier")
    tracker_runs: Dict[str, Dict[str, List[float]]] = {
        m: {k: [] for k in metrics} for m in models
    }

    for seed in range(N_SEEDS):
        seqs = simulate_longitudinal_cohort(
            items=items,
            n_students=300,
            n_steps=15,
            p_t_true=p_t_true,
            p_s_true=p_s_true,
            c_guess=c_guess,
            rapid_guess_rate=rapid_guess_rate,
            n_diag_items=3,
            seed=seed,
        )
        train_seqs = seqs[:150]
        test_seqs = seqs[150:]

        raw_train = [[1 if s.is_correct else 0 for s in seq.steps] for seq in train_seqs]
        filt_train = [
            [1 if s.is_correct else 0 for s in seq.steps if s.response_time_ms >= 1500]
            for seq in train_seqs
        ]

        em_raw = fit_bkt_em(raw_train)
        em_filt = fit_bkt_em(filt_train)

        for k in em_raw_runs:
            em_raw_runs[k].append(em_raw[k])
            em_filt_runs[k].append(em_filt[k])

        # Give EVERY model the SAME fitted (P_T, P_G, P_S) from train_seqs
        res = evaluate_bkt_variants(test_seqs, fitted_params=em_filt)
        for m in models:
            for k in metrics:
                tracker_runs[m][k].append(res[m][k])

    report = {
        "claim_scope": "validated_in_simulation_only",
        "n_seeds": N_SEEDS,
        "planted_parameters": {
            "n_students_per_seed": 300,
            "train_test_split": "150/150",
            "n_steps": 15,
            "n_diag_items": 3,
            "p_t_true": p_t_true,
            "p_s_true": p_s_true,
            "c_guess": c_guess,
            "rapid_guess_rate": rapid_guess_rate,
        },
        "em_parameter_recovery_mean_sd": {
            "raw_with_rapid_guesses": {k: _agg(v) for k, v in em_raw_runs.items()},
            "rapid_guess_filtered_rt_ge_1500ms": {k: _agg(v) for k, v in em_filt_runs.items()},
        },
        "online_mastery_tracking_mean_sd": {
            m: {k: _agg(v) for k, v in tracker_runs[m].items()} for m in models
        },
    }

    OUT_PATH.write_text(json.dumps(report, indent=2), encoding="utf-8")
    print(json.dumps(report, indent=2))
    print(f"\nSaved 10-seed Phase 4 report to: {OUT_PATH}")


if __name__ == "__main__":
    main()
