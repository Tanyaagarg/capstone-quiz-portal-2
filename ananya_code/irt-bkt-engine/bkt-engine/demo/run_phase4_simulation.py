"""
run_phase4_simulation.py — Phase 4 simulation study:
  1. Loads calibrated CHC items from `irt-engine/data/item_bank_chc_v1.json`.
  2. Simulates a 300-student × 15-step longitudinal cohort with planted
     learning rate (P(T)=0.20) and rapid-guessing mix (15% at < 1500 ms).
  3. Tests EM parameter recovery (raw vs. rapid-guess-filtered).
  4. Evaluates Standard BKT vs. IRT-Seeded 3PL BKT vs. Effort-Moderated
     IRT-Seeded 3PL BKT on latent mastery recovery and next-obs Brier score.
  5. Exports `irt-engine/data/phase4_simulation_report.json`.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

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

    seqs = simulate_longitudinal_cohort(
        items=items,
        n_students=300,
        n_steps=15,
        p_t_true=p_t_true,
        p_s_true=p_s_true,
        c_guess=c_guess,
        rapid_guess_rate=rapid_guess_rate,
        seed=42,
    )

    # 1. EM recovery on all observations vs rapid-guess-filtered sequences
    raw_obs = [[1 if s.is_correct else 0 for s in seq.steps] for seq in seqs]
    engaged_obs = [
        [1 if s.is_correct else 0 for s in seq.steps if s.response_time_ms >= 1500]
        for seq in seqs
    ]

    em_raw = fit_bkt_em(raw_obs)
    em_filtered = fit_bkt_em(engaged_obs)

    # 2. Online mastery tracking comparison
    tracker_eval = evaluate_bkt_variants(seqs, p_t_assumed=p_t_true)

    report = {
        "claim_scope": "validated_in_simulation_only",
        "planted_parameters": {
            "n_students": 300,
            "n_steps": 15,
            "p_t_true": p_t_true,
            "p_s_true": p_s_true,
            "c_guess": c_guess,
            "rapid_guess_rate": rapid_guess_rate,
        },
        "em_parameter_recovery": {
            "raw_with_rapid_guesses": em_raw,
            "rapid_guess_filtered_rt_ge_1500ms": em_filtered,
        },
        "online_mastery_tracking": tracker_eval,
    }

    OUT_PATH.write_text(json.dumps(report, indent=2), encoding="utf-8")
    print(json.dumps(report, indent=2))
    print(f"\nSaved Phase 4 simulation report to: {OUT_PATH}")


if __name__ == "__main__":
    main()
