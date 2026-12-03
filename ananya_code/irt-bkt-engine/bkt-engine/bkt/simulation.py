"""
simulation.py — Phase 4: Longitudinal BKT + rapid-guessing simulator and
EM parameter-recovery evaluator (revised: shared fitted params, non-circular
log-normal response times, real diagnostic n_attempted for theta_se).

All claims from this module are explicitly "validated in simulation".
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Dict, List, Sequence, Tuple

import numpy as np

from .engine import BKTEngine
from .parameters import (
    BKTSkillParameters,
    derive_p_g_from_irt,
    derive_p_s_from_irt,
    irt_p_correct,
    seed_p_l0_from_irt,
)
from .state import initial_state


@dataclass(frozen=True)
class SimulatedStep:
    question_id: str
    a: float
    b: float
    c: float
    true_mastered: int  # 0 or 1
    is_rapid_guess: bool
    response_time_ms: int
    is_correct: bool


@dataclass(frozen=True)
class SimulatedStudentSequence:
    student_id: str
    theta_true: float
    theta_est: float
    theta_se: float
    p_l0_true: float
    diag_n_correct: int
    diag_n_attempted: int
    diag_difficulties: Tuple[float, ...]
    steps: Tuple[SimulatedStep, ...]


def simulate_longitudinal_cohort(
    items: Sequence[Tuple[str, float, float, float]],
    n_students: int = 200,
    n_steps: int = 15,
    p_t_true: float = 0.20,
    p_s_true: float = 0.10,
    c_guess: float = 0.25,
    rapid_guess_rate: float = 0.15,
    rapid_rt_median_ms: float = 1300.0,
    engaged_rt_median_ms: float = 5500.0,
    n_diag_items: int = 3,
    seed: int = 42,
) -> List[SimulatedStudentSequence]:
    """Simulate a longitudinal practice cohort with non-circular RT and diagnostic attempts."""
    rng = np.random.default_rng(seed)
    n_bank = len(items)
    sequences: List[SimulatedStudentSequence] = []

    for i in range(n_students):
        theta_true = float(rng.normal(0.0, 1.0))
        theta_se = float(rng.uniform(0.25, 0.85))
        theta_est = theta_true + float(rng.normal(0.0, theta_se * 0.5))

        mean_b = float(np.mean([it[2] for it in items]))
        p_l0_true = 1.0 / (1.0 + math.exp(-(theta_true - mean_b)))
        mastered = int(rng.random() < p_l0_true)

        # Simulate prior diagnostic items on this skill so n_attempted > 0
        diag_idx = rng.integers(0, n_bank, size=n_diag_items)
        diag_bs = tuple(float(items[int(d)][2]) for d in diag_idx)
        diag_corr = 0
        for d in diag_idx:
            _, a_d, b_d, c_d = items[int(d)]
            p_d = irt_p_correct(theta_true, b_d, a_d, c=c_d)
            if rng.random() < p_d:
                diag_corr += 1

        steps: List[SimulatedStep] = []
        chosen_indices = rng.integers(0, n_bank, size=n_steps)
        for idx in chosen_indices:
            qid, a_j, b_j, c_j = items[int(idx)]
            is_rg = bool(rng.random() < rapid_guess_rate)

            # Overlapping log-normal response times (non-circular with 1500ms detector)
            if is_rg:
                rt_ms = int(np.clip(np.exp(rng.normal(math.log(rapid_rt_median_ms), 0.45)), 300, 10000))
                is_corr = bool(rng.random() < c_guess)
            else:
                rt_ms = int(np.clip(np.exp(rng.normal(math.log(engaged_rt_median_ms), 0.65)), 400, 60000))
                p_corr = (1.0 - p_s_true) if mastered == 1 else c_guess
                is_corr = bool(rng.random() < p_corr)

            steps.append(
                SimulatedStep(
                    question_id=qid,
                    a=a_j,
                    b=b_j,
                    c=c_j,
                    true_mastered=mastered,
                    is_rapid_guess=is_rg,
                    response_time_ms=rt_ms,
                    is_correct=is_corr,
                )
            )

            if mastered == 0 and rng.random() < p_t_true:
                mastered = 1

        sequences.append(
            SimulatedStudentSequence(
                student_id=f"sim_{i:04d}",
                theta_true=theta_true,
                theta_est=theta_est,
                theta_se=theta_se,
                p_l0_true=p_l0_true,
                diag_n_correct=diag_corr,
                diag_n_attempted=n_diag_items,
                diag_difficulties=diag_bs,
                steps=tuple(steps),
            )
        )

    return sequences


def fit_bkt_em(
    obs_sequences: Sequence[Sequence[int]],
    max_iter: int = 40,
    tol: float = 1e-5,
) -> Dict[str, float]:
    """Fit (P_L0, P_T, P_G, P_S) via Baum-Welch EM on binary sequences."""
    p_l0 = 0.25
    p_t = 0.15
    p_g = 0.25
    p_s = 0.10
    prev_ll = -float("inf")

    for _ in range(max_iter):
        init_mastered = 0.0
        n_seq = 0
        trans_num = 0.0
        trans_den = 0.0
        guess_num = 0.0
        guess_den = 0.0
        slip_num = 0.0
        slip_den = 0.0
        total_ll = 0.0

        for seq in obs_sequences:
            T = len(seq)
            if T == 0:
                continue
            n_seq += 1
            emit = np.zeros((T, 2), dtype=np.float64)
            for t, obs in enumerate(seq):
                emit[t, 0] = p_g if obs == 1 else (1.0 - p_g)
                emit[t, 1] = (1.0 - p_s) if obs == 1 else p_s

            A = np.array([[1.0 - p_t, p_t], [0.0, 1.0]], dtype=np.float64)
            pi = np.array([1.0 - p_l0, p_l0], dtype=np.float64)

            alpha = np.zeros((T, 2), dtype=np.float64)
            scales = np.zeros(T, dtype=np.float64)

            alpha[0] = pi * emit[0]
            scales[0] = max(float(np.sum(alpha[0])), 1e-12)
            alpha[0] /= scales[0]
            for t in range(1, T):
                alpha[t] = (alpha[t - 1] @ A) * emit[t]
                scales[t] = max(float(np.sum(alpha[t])), 1e-12)
                alpha[t] /= scales[t]

            total_ll += float(np.sum(np.log(scales)))

            beta = np.ones((T, 2), dtype=np.float64)
            for t in range(T - 2, -1, -1):
                beta[t] = A @ (emit[t + 1] * beta[t + 1])
                beta[t] /= max(scales[t + 1], 1e-12)

            gamma = alpha * beta
            gamma /= np.maximum(np.sum(gamma, axis=1, keepdims=True), 1e-12)

            init_mastered += float(gamma[0, 1])

            for t in range(T):
                obs = seq[t]
                guess_den += float(gamma[t, 0])
                slip_den += float(gamma[t, 1])
                if obs == 1:
                    guess_num += float(gamma[t, 0])
                else:
                    slip_num += float(gamma[t, 1])

            for t in range(T - 1):
                xi_01 = alpha[t, 0] * A[0, 1] * emit[t + 1, 1] * beta[t + 1, 1]
                xi_00 = alpha[t, 0] * A[0, 0] * emit[t + 1, 0] * beta[t + 1, 0]
                denom = xi_00 + xi_01
                if denom > 1e-12:
                    trans_num += float(gamma[t, 0] * (xi_01 / denom))
                    trans_den += float(gamma[t, 0])

        p_l0 = float(np.clip(init_mastered / max(n_seq, 1), 0.01, 0.99))
        p_t = float(np.clip(trans_num / max(trans_den, 1e-8), 0.01, 0.95))
        p_g = float(np.clip(guess_num / max(guess_den, 1e-8), 0.01, 0.49))
        p_s = float(np.clip(slip_num / max(slip_den, 1e-8), 0.01, 0.49))

        if abs(total_ll - prev_ll) < tol:
            break
        prev_ll = total_ll

    return {
        "p_l0": round(p_l0, 4),
        "p_t": round(p_t, 4),
        "p_g": round(p_g, 4),
        "p_s": round(p_s, 4),
    }


def evaluate_bkt_variants(
    test_sequences: Sequence[SimulatedStudentSequence],
    fitted_params: Dict[str, float],
) -> Dict[str, Dict[str, float]]:
    """Compare Standard, IRT-Seeded 3PL, and Effort-Moderated IRT-Seeded 3PL BKT
    using the SAME fitted (P_T, P_G, P_S) for all three models."""
    engine = BKTEngine()
    p_l0_fit = fitted_params["p_l0"]
    p_t_fit = fitted_params["p_t"]
    p_g_fit = fitted_params["p_g"]
    p_s_fit = fitted_params["p_s"]

    std_params = BKTSkillParameters(
        p_l0=p_l0_fit,
        p_t=p_t_fit,
        p_g=p_g_fit,
        p_s=p_s_fit,
        skill_id="sim_skill",
        irt_derived=False,
    )

    results: Dict[str, Dict[str, float]] = {}

    for mode in ("standard_bkt", "irt_seeded_3pl_bkt", "effort_moderated_irt_3pl_bkt"):
        true_states: List[int] = []
        pred_pl: List[float] = []
        true_obs: List[int] = []
        pred_obs: List[float] = []

        for seq in test_sequences:
            if mode == "standard_bkt":
                state = initial_state(seq.student_id, "sim_skill", std_params.p_l0)
                params = std_params
            else:
                p_l0 = seed_p_l0_from_irt(
                    theta=seq.theta_est,
                    bloom_difficulties=seq.diag_difficulties,
                    n_correct=seq.diag_n_correct,
                    n_attempted=seq.diag_n_attempted,
                    c=0.25,
                    theta_se=seq.theta_se,
                )
                state = initial_state(seq.student_id, "sim_skill", p_l0)
                params = BKTSkillParameters(
                    p_l0=p_l0,
                    p_t=p_t_fit,
                    p_g=p_g_fit,
                    p_s=p_s_fit,
                    skill_id="sim_skill",
                    irt_derived=True,
                )

            for step in seq.steps:
                if mode == "standard_bkt":
                    p_g_eff, p_s_eff = params.p_g, params.p_s
                else:
                    p_g_eff = derive_p_g_from_irt(seq.theta_est, step.b, step.a, c=step.c)
                    p_s_eff = derive_p_s_from_irt(seq.theta_est, step.b, step.a, c=step.c)

                p_corr_pred = state.p_l * (1.0 - p_s_eff) + (1.0 - state.p_l) * p_g_eff
                true_obs.append(int(step.is_correct))
                pred_obs.append(float(p_corr_pred))

                if mode == "effort_moderated_irt_3pl_bkt":
                    upd = engine.update(
                        state=state,
                        params=params,
                        is_correct=step.is_correct,
                        override_p_g=p_g_eff,
                        override_p_s=p_s_eff,
                        response_time_ms=step.response_time_ms,
                        theta=seq.theta_est,
                        difficulty=step.b,
                        discrimination=step.a,
                    )
                elif mode == "irt_seeded_3pl_bkt":
                    upd = engine.update(
                        state=state,
                        params=params,
                        is_correct=step.is_correct,
                        override_p_g=p_g_eff,
                        override_p_s=p_s_eff,
                    )
                else:
                    upd = engine.update(
                        state=state,
                        params=params,
                        is_correct=step.is_correct,
                    )
                state = upd.new_state
                true_states.append(step.true_mastered)
                pred_pl.append(state.p_l)

        t_arr = np.asarray(true_states, dtype=np.float64)
        p_arr = np.asarray(pred_pl, dtype=np.float64)
        rmse = float(np.sqrt(np.mean((p_arr - t_arr) ** 2)))
        corr = float(np.corrcoef(p_arr, t_arr)[0, 1])
        acc = float(np.mean((p_arr >= 0.5) == (t_arr == 1.0)))

        o_arr = np.asarray(true_obs, dtype=np.float64)
        po_arr = np.asarray(pred_obs, dtype=np.float64)
        brier = float(np.mean((po_arr - o_arr) ** 2))

        results[mode] = {
            "mastery_rmse": round(rmse, 4),
            "mastery_r": round(corr, 4),
            "mastery_acc_05": round(acc, 4),
            "next_obs_brier": round(brier, 4),
        }

    return results
