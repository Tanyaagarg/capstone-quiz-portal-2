"""Unit tests for Phase 4: 3PL/theta-SE bridge and longitudinal simulation."""

from __future__ import annotations

import pytest

from bkt.parameters import (
    derive_p_g_from_irt,
    derive_prior_strength_from_theta_se,
    irt_p_correct,
    seed_p_l0_from_irt,
)
from bkt.simulation import (
    evaluate_bkt_variants,
    fit_bkt_em,
    simulate_longitudinal_cohort,
)


def test_3pl_bridge_respects_guessing_floor_and_theta_se_prior_strength() -> None:
    # 3PL probability stays >= c=0.25 even at very low theta
    p = irt_p_correct(theta=-4.0, b=2.0, a=1.5, c=0.25)
    assert p >= 0.25

    # derive_p_g_from_irt with c=0.25 respects the 0.25 floor even for easy items
    p_g = derive_p_g_from_irt(theta=3.0, b=-2.0, a=1.5, c=0.25)
    assert p_g >= 0.25

    # Higher theta_se -> lower prior strength (more weight on observed data)
    k_tight = derive_prior_strength_from_theta_se(0.25)
    k_wide = derive_prior_strength_from_theta_se(0.90)
    assert k_tight > k_wide

    # seed_p_l0_from_irt accepts c and theta_se cleanly
    p_l0 = seed_p_l0_from_irt(
        theta=1.0, bloom_difficulties=[0.0, 0.5], n_correct=1, n_attempted=2, c=0.25, theta_se=0.4
    )
    assert 0.0 < p_l0 < 1.0


def test_longitudinal_simulation_and_em_recovery() -> None:
    items = [
        ("q1", 1.2, -0.5, 0.25),
        ("q2", 1.5, 0.0, 0.25),
        ("q3", 1.1, 0.5, 0.25),
    ]
    seqs = simulate_longitudinal_cohort(
        items=items,
        n_students=80,
        n_steps=10,
        p_t_true=0.20,
        p_s_true=0.10,
        c_guess=0.25,
        rapid_guess_rate=0.10,
        seed=7,
    )
    assert len(seqs) == 80
    assert all(len(s.steps) == 10 for s in seqs)

    obs = [[1 if st.is_correct else 0 for st in s.steps] for s in seqs]
    em = fit_bkt_em(obs, max_iter=20)
    assert 0.01 <= em["p_t"] <= 0.95
    assert 0.01 <= em["p_g"] <= 0.49
    assert 0.01 <= em["p_s"] <= 0.49

    tracker_res = evaluate_bkt_variants(seqs, p_t_assumed=0.20)
    assert tracker_res["irt_seeded_3pl_bkt"]["mastery_rmse"] < tracker_res["standard_bkt"]["mastery_rmse"]
    assert tracker_res["effort_moderated_irt_3pl_bkt"]["mastery_r"] > 0.5
