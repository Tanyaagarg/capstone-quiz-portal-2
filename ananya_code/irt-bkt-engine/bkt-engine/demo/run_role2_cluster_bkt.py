"""
run_role2_cluster_bkt.py — Role 2: Cluster-specific BKT (fast vs slow learners).

Plants two learner types:
  - fast: P(T) = 0.35
  - slow: P(T) = 0.08
with P(fast) = sigmoid(0.5 * theta).
Clusters training students on pretest features (theta_hat, theta_se,
median_log_rt, skip_rate), fits EM per cluster (shrunk toward overall),
and compares 4 models over 10 seeds on held-out students.
"""

from __future__ import annotations

import json
import math
import sys
from pathlib import Path
from typing import Dict, List, Tuple

import numpy as np
from sklearn.cluster import KMeans
from sklearn.preprocessing import StandardScaler

_BKT_ROOT = Path(__file__).resolve().parent.parent
_IRT_BKT_ROOT = _BKT_ROOT.parent
if str(_BKT_ROOT) not in sys.path:
    sys.path.insert(0, str(_BKT_ROOT))

from bkt.engine import BKTEngine
from bkt.parameters import BKTSkillParameters, irt_p_correct, seed_p_l0_from_irt
from bkt.simulation import fit_bkt_em
from bkt.state import initial_state

OUT_PATH = _IRT_BKT_ROOT / "irt-engine" / "data" / "role2_cluster_bkt_report.json"
N_SEEDS = 10
SHRINK_N0 = 20.0


def _sigmoid(x: float) -> float:
    return 1.0 / (1.0 + math.exp(-max(-35.0, min(35.0, x))))


def _simulate_heterogeneous_cohort(
    n_students: int = 300,
    n_steps: int = 15,
    seed: int = 0,
) -> List[Dict[str, object]]:
    rng = np.random.default_rng(seed)
    students = []
    for i in range(n_students):
        theta = float(rng.normal(0.0, 1.0))
        theta_se = float(rng.uniform(0.3, 0.7))
        theta_hat = theta + float(rng.normal(0.0, theta_se * 0.5))

        is_fast = bool(rng.random() < _sigmoid(0.5 * theta))
        p_t_true = 0.35 if is_fast else 0.08
        p_l0_true = _sigmoid(theta)
        mastered = int(rng.random() < p_l0_true)

        # Pretest behavioral features correlated with learner speed
        median_log_rt = float(rng.normal(math.log(3500.0 if is_fast else 6500.0), 0.35))
        skip_rate = float(np.clip(rng.normal(0.02 if is_fast else 0.08, 0.03), 0.0, 0.5))

        diag_bs = [float(rng.uniform(-1.0, 1.0)) for _ in range(3)]
        diag_corr = sum(1 for b in diag_bs if rng.random() < irt_p_correct(theta, b, 1.2, c=0.25))

        obs_seq = []
        true_seq = []
        for _ in range(n_steps):
            p_corr = 0.90 if mastered == 1 else 0.25
            obs_seq.append(1 if rng.random() < p_corr else 0)
            true_seq.append(mastered)
            if mastered == 0 and rng.random() < p_t_true:
                mastered = 1

        students.append(
            {
                "id": f"s_{i}",
                "theta": theta,
                "theta_hat": theta_hat,
                "theta_se": theta_se,
                "features": [theta_hat, theta_se, median_log_rt, skip_rate],
                "diag_bs": diag_bs,
                "diag_corr": diag_corr,
                "obs": obs_seq,
                "true_m": true_seq,
            }
        )
    return students


def _eval_model(
    test_students: List[Dict[str, object]],
    cluster_labels: np.ndarray,
    overall_fit: Dict[str, float],
    cluster_fits: Dict[int, Dict[str, float]],
    use_cluster: bool,
    use_irt_seed: bool,
) -> Dict[str, float]:
    engine = BKTEngine()
    true_m, pred_m, y_obs, p_obs = [], [], [], []

    for idx, stu in enumerate(test_students):
        cid = int(cluster_labels[idx])
        fit = cluster_fits[cid] if use_cluster else overall_fit
        if use_irt_seed:
            p_l0 = seed_p_l0_from_irt(
                theta=float(stu["theta_hat"]),
                bloom_difficulties=stu["diag_bs"],  # type: ignore[arg-type]
                n_correct=int(stu["diag_corr"]),
                n_attempted=3,
                c=0.25,
                theta_se=float(stu["theta_se"]),
            )
        else:
            p_l0 = fit["p_l0"]

        params = BKTSkillParameters(
            p_l0=p_l0, p_t=fit["p_t"], p_g=fit["p_g"], p_s=fit["p_s"], skill_id="s"
        )
        state = initial_state(str(stu["id"]), "s", p_l0)

        for obs, tm in zip(stu["obs"], stu["true_m"]):  # type: ignore[arg-type]
            p_pred = state.p_l * (1.0 - params.p_s) + (1.0 - state.p_l) * params.p_g
            y_obs.append(obs)
            p_obs.append(float(np.clip(p_pred, 1e-12, 1.0 - 1e-12)))

            state = engine.update(state=state, params=params, is_correct=bool(obs == 1)).new_state
            true_m.append(tm)
            pred_m.append(state.p_l)

    y_arr = np.asarray(y_obs, dtype=np.float64)
    p_arr = np.asarray(p_obs, dtype=np.float64)
    logloss = float(-np.mean(y_arr * np.log(p_arr) + (1.0 - y_arr) * np.log(1.0 - p_arr)))
    rmse = float(np.sqrt(np.mean((np.asarray(pred_m) - np.asarray(true_m)) ** 2)))
    return {"log_loss": round(logloss, 4), "mastery_rmse": round(rmse, 4)}


def main() -> None:
    models = (
        "one_bkt_for_everyone",
        "per_cluster_bkt",
        "irt_seeded_p_l0",
        "per_cluster_bkt_with_irt_seeding",
    )
    runs: Dict[str, Dict[str, List[float]]] = {
        m: {"log_loss": [], "mastery_rmse": []} for m in models
    }
    corrs: List[float] = []

    for seed in range(N_SEEDS):
        cohort = _simulate_heterogeneous_cohort(n_students=300, n_steps=15, seed=seed)
        train, test = cohort[:150], cohort[150:]

        X_tr = np.array([s["features"] for s in train], dtype=np.float64)
        X_te = np.array([s["features"] for s in test], dtype=np.float64)
        scaler = StandardScaler()
        X_tr_s = scaler.fit_transform(X_tr)
        X_te_s = scaler.transform(X_te)

        km = KMeans(n_clusters=2, n_init=20, random_state=seed)
        tr_labels = km.fit_predict(X_tr_s)
        te_labels = km.predict(X_te_s)

        te_thetas = np.array([s["theta"] for s in test], dtype=np.float64)
        corrs.append(abs(float(np.corrcoef(te_labels, te_thetas)[0, 1])))

        overall_fit = fit_bkt_em([s["obs"] for s in train])  # type: ignore[arg-type]
        cluster_fits: Dict[int, Dict[str, float]] = {}
        for cid in (0, 1):
            sub = [s["obs"] for s, lbl in zip(train, tr_labels) if lbl == cid]
            raw_c = fit_bkt_em(sub)  # type: ignore[arg-type]
            n_k = len(sub)
            cluster_fits[cid] = {
                k: round((n_k * raw_c[k] + SHRINK_N0 * overall_fit[k]) / (n_k + SHRINK_N0), 4)
                for k in ("p_l0", "p_t", "p_g", "p_s")
            }

        for m_name, uc, ui in (
            ("one_bkt_for_everyone", False, False),
            ("per_cluster_bkt", True, False),
            ("irt_seeded_p_l0", False, True),
            ("per_cluster_bkt_with_irt_seeding", True, True),
        ):
            res = _eval_model(test, te_labels, overall_fit, cluster_fits, uc, ui)
            runs[m_name]["log_loss"].append(res["log_loss"])
            runs[m_name]["mastery_rmse"].append(res["mastery_rmse"])

    summary = {
        "n_seeds": N_SEEDS,
        "abs_corr_cluster_theta_mean": round(float(np.mean(corrs)), 4),
        "models": {
            m: {
                k: {"mean": round(float(np.mean(v)), 4), "sd": round(float(np.std(v, ddof=1)), 4)}
                for k, v in runs[m].items()
            }
            for m in models
        },
    }
    OUT_PATH.write_text(json.dumps(summary, indent=2), encoding="utf-8")
    print(json.dumps(summary, indent=2))


if __name__ == "__main__":
    main()
