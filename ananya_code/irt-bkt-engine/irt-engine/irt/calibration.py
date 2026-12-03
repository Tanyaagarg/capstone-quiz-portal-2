"""
calibration.py — Phase 1: 3PL/2PL MML/EM item calibration and EAP scoring.

Responsibility
--------------
1. `fit_irt_mml`: Fits item discrimination (a_j) and difficulty (b_j) from an
   observable response matrix using Marginal Maximum Likelihood via EM
   (Gauss/grid quadrature over theta) with mild BILOG-style priors and
   fixed guessing parameter c (0.25 for 4-option 3PL; 0.0 for 2PL).
2. `estimate_theta_eap`: Computes Expected A Posteriori (EAP) ability
   estimates and posterior standard deviations for a student, avoiding
   the non-existence and multimodality issues of 3PL MLE.
3. `save_item_bank` / `load_item_bank`: Persists and loads versioned JSON
   item-bank artifacts (e.g. `item_bank_chc_v1.json`).
"""

from __future__ import annotations

import json
import math
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Dict, List, Mapping, Optional, Sequence, Tuple

import numpy as np
from scipy.optimize import minimize

from .chc_dataset import CHCDataset
from .theta import AnswerRecord

DEFAULT_THETA_MIN = -4.0
DEFAULT_THETA_MAX = 4.0
DEFAULT_N_QUAD = 121
DEFAULT_C_3PL = 0.25

# Mild BILOG-style priors to stabilize estimation at N ≈ 150:
#   log(a) ~ N(0.0, 0.5^2)
#   b      ~ N(0.0, 2.0^2)
PRIOR_LOG_A_MEAN = 0.0
PRIOR_LOG_A_SD = 0.5
PRIOR_B_MEAN = 0.0
PRIOR_B_SD = 2.0

A_BOUNDS = (0.2, 4.0)
B_BOUNDS = (-4.0, 4.0)
PROB_EPS = 1e-12


@dataclass(frozen=True)
class CalibratedItem:
    """Calibrated IRT parameters and standard errors for one question."""

    question_id: str
    a: float
    b: float
    c: float
    a_se: float
    b_se: float
    chapter: str = ""
    order_index: int = 0


@dataclass(frozen=True)
class CalibrationResult:
    """Output of `fit_irt_mml()`."""

    items: Tuple[CalibratedItem, ...]
    model_type: str  # "3PL" or "2PL"
    c_fixed: float
    skip_policy: str
    n_students: int
    n_items: int
    n_iter: int
    converged: bool
    marginal_log_likelihood: float

    def as_dict(self) -> Dict[str, CalibratedItem]:
        return {item.question_id: item for item in self.items}


@dataclass(frozen=True)
class EAPResult:
    """Output of `estimate_theta_eap()`."""

    theta: float
    standard_error: float
    marginal_log_likelihood: float
    n_responses: int
    prior_mean: float
    prior_sd: float


def icc_3pl(
    theta: np.ndarray | float,
    a: np.ndarray | float,
    b: np.ndarray | float,
    c: np.ndarray | float = DEFAULT_C_3PL,
) -> np.ndarray | float:
    """3PL Item Characteristic Curve: c + (1 - c) * sigmoid(a * (theta - b))."""
    z = np.clip(a * (theta - b), -35.0, 35.0)
    sig = 1.0 / (1.0 + np.exp(-z))
    p = c + (1.0 - c) * sig
    return np.clip(p, PROB_EPS, 1.0 - PROB_EPS)


def make_quadrature_grid(
    theta_min: float = DEFAULT_THETA_MIN,
    theta_max: float = DEFAULT_THETA_MAX,
    n_quad: int = DEFAULT_N_QUAD,
    prior_mean: float = 0.0,
    prior_sd: float = 1.0,
) -> Tuple[np.ndarray, np.ndarray]:
    """Return (grid_points, normalized_prior_weights) for N(prior_mean, prior_sd^2)."""
    if prior_sd <= 0:
        raise ValueError(f"prior_sd must be > 0, got {prior_sd}")
    grid = np.linspace(theta_min, theta_max, n_quad, dtype=np.float64)
    log_w = -0.5 * ((grid - prior_mean) / prior_sd) ** 2
    log_w -= np.max(log_w)
    w = np.exp(log_w)
    w /= np.sum(w)
    return grid, w


def _e_step(
    resp: np.ndarray,
    obs_mask: np.ndarray,
    grid: np.ndarray,
    prior_w: np.ndarray,
    a: np.ndarray,
    b: np.ndarray,
    c: float,
) -> Tuple[np.ndarray, np.ndarray, np.ndarray, float]:
    """Compute student posteriors and expected (N_qj, R_qj) counts."""
    # P: shape (Q, J)
    p = icc_3pl(grid[:, None], a[None, :], b[None, :], c)
    log_p = np.log(p)
    log_q = np.log(1.0 - p)

    # Replace NaNs in resp with 0; zero out unobserved entries via obs_mask.
    u = np.where(obs_mask, resp, 0.0)
    obs_f = obs_mask.astype(np.float64)

    # log_L[i, q] = sum_j obs[i,j] * (u[i,j]*log_p[q,j] + (1-u[i,j])*log_q[q,j])
    # Matrix multiply: (N, J) @ (J, Q) -> (N, Q)
    log_lik = u @ log_p.T + (obs_f - u) @ log_q.T
    log_joint = log_lik + np.log(prior_w[None, :] + PROB_EPS)

    max_lj = np.max(log_joint, axis=1, keepdims=True)
    log_marginal_i = max_lj[:, 0] + np.log(np.sum(np.exp(log_joint - max_lj), axis=1))
    marginal_ll = float(np.sum(log_marginal_i))

    post = np.exp(log_joint - log_marginal_i[:, None])  # (N, Q)

    # Expected counts at each quadrature point for each item:
    # N_qj = sum_i obs[i,j] * post[i,q]  -> (Q, J)
    # R_qj = sum_i u[i,j] * post[i,q]    -> (Q, J)
    n_qj = post.T @ obs_f
    r_qj = post.T @ u
    return post, n_qj, r_qj, marginal_ll


def _item_neg_log_posterior(
    params: np.ndarray,
    grid: np.ndarray,
    n_q: np.ndarray,
    r_q: np.ndarray,
    c: float,
    use_priors: bool,
) -> float:
    """Negative expected log-posterior for a single item j."""
    a_j, b_j = float(params[0]), float(params[1])
    p_q = icc_3pl(grid, a_j, b_j, c)
    ll = float(np.sum(r_q * np.log(p_q) + (n_q - r_q) * np.log(1.0 - p_q)))
    if not use_priors:
        return -ll
    log_a = math.log(max(a_j, 1e-6))
    prior_a = -0.5 * ((log_a - PRIOR_LOG_A_MEAN) / PRIOR_LOG_A_SD) ** 2 - log_a
    prior_b = -0.5 * ((b_j - PRIOR_B_MEAN) / PRIOR_B_SD) ** 2
    return -(ll + prior_a + prior_b)


def _item_standard_errors(
    a_j: float,
    b_j: float,
    grid: np.ndarray,
    n_q: np.ndarray,
    r_q: np.ndarray,
    c: float,
    use_priors: bool,
) -> Tuple[float, float]:
    """Approximate (a_se, b_se) from the numerical Hessian of the item log-posterior."""
    eps_a = 1e-3
    eps_b = 1e-3
    f0 = _item_neg_log_posterior(np.array([a_j, b_j]), grid, n_q, r_q, c, use_priors)

    f_ap = _item_neg_log_posterior(np.array([a_j + eps_a, b_j]), grid, n_q, r_q, c, use_priors)
    f_am = _item_neg_log_posterior(np.array([a_j - eps_a, b_j]), grid, n_q, r_q, c, use_priors)
    f_bp = _item_neg_log_posterior(np.array([a_j, b_j + eps_b]), grid, n_q, r_q, c, use_priors)
    f_bm = _item_neg_log_posterior(np.array([a_j, b_j - eps_b]), grid, n_q, r_q, c, use_priors)

    f_pp = _item_neg_log_posterior(
        np.array([a_j + eps_a, b_j + eps_b]), grid, n_q, r_q, c, use_priors
    )
    f_pm = _item_neg_log_posterior(
        np.array([a_j + eps_a, b_j - eps_b]), grid, n_q, r_q, c, use_priors
    )
    f_mp = _item_neg_log_posterior(
        np.array([a_j - eps_a, b_j + eps_b]), grid, n_q, r_q, c, use_priors
    )
    f_mm = _item_neg_log_posterior(
        np.array([a_j - eps_a, b_j - eps_b]), grid, n_q, r_q, c, use_priors
    )

    h_aa = (f_ap - 2.0 * f0 + f_am) / (eps_a ** 2)
    h_bb = (f_bp - 2.0 * f0 + f_bm) / (eps_b ** 2)
    h_ab = (f_pp - f_pm - f_mp + f_mm) / (4.0 * eps_a * eps_b)

    hess = np.array([[h_aa, h_ab], [h_ab, h_bb]], dtype=np.float64)
    try:
        cov = np.linalg.inv(hess)
        a_se = float(math.sqrt(max(cov[0, 0], 1e-8)))
        b_se = float(math.sqrt(max(cov[1, 1], 1e-8)))
    except np.linalg.LinAlgError:
        a_se = float(1.0 / math.sqrt(max(h_aa, 1e-4)))
        b_se = float(1.0 / math.sqrt(max(h_bb, 1e-4)))
    return a_se, b_se


def fit_irt_mml(
    dataset: CHCDataset,
    c_fixed: float = DEFAULT_C_3PL,
    max_iter: int = 40,
    tol: float = 1e-4,
    n_quad: int = DEFAULT_N_QUAD,
    use_priors: bool = True,
) -> CalibrationResult:
    """Fit 3PL (c_fixed > 0) or 2PL (c_fixed == 0) item parameters via MML/EM."""
    if not (0.0 <= c_fixed < 1.0):
        raise ValueError(f"c_fixed must be in [0, 1), got {c_fixed}")

    resp = dataset.response_matrix
    obs_mask = ~np.isnan(resp)
    n_students, n_items = resp.shape

    grid, prior_w = make_quadrature_grid(n_quad=n_quad)

    # Smart initialization from observed item proportions
    item_p = np.nanmean(resp, axis=0)
    adj_p = np.clip((item_p - c_fixed) / (1.0 - c_fixed), 0.05, 0.95)
    b = np.clip(-np.log(adj_p / (1.0 - adj_p)), B_BOUNDS[0], B_BOUNDS[1])
    a = np.ones(n_items, dtype=np.float64)

    prev_ll = -float("inf")
    converged = False
    n_iter = 0
    n_qj = np.zeros((n_quad, n_items), dtype=np.float64)
    r_qj = np.zeros((n_quad, n_items), dtype=np.float64)

    for it in range(1, max_iter + 1):
        n_iter = it
        _, n_qj, r_qj, marginal_ll = _e_step(resp, obs_mask, grid, prior_w, a, b, c_fixed)

        max_param_delta = 0.0
        for j in range(n_items):
            res = minimize(
                _item_neg_log_posterior,
                x0=np.array([a[j], b[j]], dtype=np.float64),
                args=(grid, n_qj[:, j], r_qj[:, j], c_fixed, use_priors),
                method="L-BFGS-B",
                bounds=[A_BOUNDS, B_BOUNDS],
            )
            a_new, b_new = float(res.x[0]), float(res.x[1])
            max_param_delta = max(max_param_delta, abs(a_new - a[j]), abs(b_new - b[j]))
            a[j] = a_new
            b[j] = b_new

        if it > 1 and abs(marginal_ll - prev_ll) < tol and max_param_delta < tol:
            converged = True
            break
        prev_ll = marginal_ll

    # Final E-step at converged parameters for SEs and final log-likelihood
    _, n_qj, r_qj, marginal_ll = _e_step(resp, obs_mask, grid, prior_w, a, b, c_fixed)

    calibrated_items: List[CalibratedItem] = []
    for j, qid in enumerate(dataset.question_ids):
        a_se, b_se = _item_standard_errors(
            float(a[j]), float(b[j]), grid, n_qj[:, j], r_qj[:, j], c_fixed, use_priors
        )
        calibrated_items.append(
            CalibratedItem(
                question_id=qid,
                a=round(float(a[j]), 6),
                b=round(float(b[j]), 6),
                c=round(float(c_fixed), 6),
                a_se=round(a_se, 6),
                b_se=round(b_se, 6),
                chapter=dataset.question_chapters.get(qid, ""),
                order_index=dataset.question_order.get(qid, 0),
            )
        )

    return CalibrationResult(
        items=tuple(calibrated_items),
        model_type="3PL" if c_fixed > 0 else "2PL",
        c_fixed=float(c_fixed),
        skip_policy=dataset.skip_policy,
        n_students=n_students,
        n_items=n_items,
        n_iter=n_iter,
        converged=converged,
        marginal_log_likelihood=round(marginal_ll, 6),
    )


def estimate_theta_eap(
    responses: Sequence[AnswerRecord],
    item_params: Mapping[str, CalibratedItem | Tuple[float, float, float]],
    prior_mean: float = 0.0,
    prior_sd: float = 1.0,
    n_quad: int = DEFAULT_N_QUAD,
) -> Tuple[EAPResult, np.ndarray, np.ndarray]:
    """Compute EAP theta, SE, and posterior weights over the quadrature grid.

    Returns
    -------
    (EAPResult, grid, posterior_weights)
    """
    if not responses:
        raise ValueError("Cannot estimate theta with zero responses")

    grid, prior_w = make_quadrature_grid(
        n_quad=n_quad, prior_mean=prior_mean, prior_sd=prior_sd
    )
    log_lik = np.zeros_like(grid)

    for rec in responses:
        p_entry = item_params.get(rec.question_id)
        if p_entry is None:
            raise KeyError(f"Question {rec.question_id!r} missing from item_params")
        if isinstance(p_entry, CalibratedItem):
            a_j, b_j, c_j = p_entry.a, p_entry.b, p_entry.c
        else:
            a_j, b_j, c_j = p_entry
        p = icc_3pl(grid, a_j, b_j, c_j)
        log_lik += np.log(p) if rec.is_correct else np.log(1.0 - p)

    log_joint = log_lik + np.log(prior_w + PROB_EPS)
    max_lj = float(np.max(log_joint))
    log_marginal = max_lj + float(np.log(np.sum(np.exp(log_joint - max_lj))))
    post = np.exp(log_joint - log_marginal)

    theta_eap = float(np.sum(grid * post))
    var_eap = float(np.sum(((grid - theta_eap) ** 2) * post))
    se_eap = math.sqrt(max(var_eap, 1e-12))

    return (
        EAPResult(
            theta=theta_eap,
            standard_error=se_eap,
            marginal_log_likelihood=log_marginal,
            n_responses=len(responses),
            prior_mean=prior_mean,
            prior_sd=prior_sd,
        ),
        grid,
        post,
    )


def heldout_log_likelihood(
    dataset: CHCDataset,
    item_params: Mapping[str, CalibratedItem],
    n_quad: int = DEFAULT_N_QUAD,
) -> float:
    """Evaluate marginal log-likelihood of a dataset under fixed item_params."""
    resp = dataset.response_matrix
    obs_mask = ~np.isnan(resp)
    grid, prior_w = make_quadrature_grid(n_quad=n_quad)
    a = np.array([item_params[q].a for q in dataset.question_ids], dtype=np.float64)
    b = np.array([item_params[q].b for q in dataset.question_ids], dtype=np.float64)
    c = np.array([item_params[q].c for q in dataset.question_ids], dtype=np.float64)

    p = icc_3pl(grid[:, None], a[None, :], b[None, :], c[None, :])
    u = np.where(obs_mask, resp, 0.0)
    obs_f = obs_mask.astype(np.float64)
    log_lik = u @ np.log(p).T + (obs_f - u) @ np.log(1.0 - p).T
    log_joint = log_lik + np.log(prior_w[None, :] + PROB_EPS)
    max_lj = np.max(log_joint, axis=1, keepdims=True)
    log_marg = max_lj[:, 0] + np.log(np.sum(np.exp(log_joint - max_lj), axis=1))
    return float(np.sum(log_marg))


def save_item_bank(
    result: CalibrationResult,
    output_path: str | Path,
    version: str = "chc_v1",
    extra_metadata: Optional[Dict[str, object]] = None,
) -> Path:
    """Serialize calibrated item bank to a versioned JSON artifact."""
    path = Path(output_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = {
        "version": version,
        "created_at": datetime.now(timezone.utc).isoformat(),
        "model_type": result.model_type,
        "c_fixed": result.c_fixed,
        "skip_policy": result.skip_policy,
        "n_students": result.n_students,
        "n_items": result.n_items,
        "n_iter": result.n_iter,
        "converged": result.converged,
        "marginal_log_likelihood": result.marginal_log_likelihood,
        "metadata": extra_metadata or {},
        "items": [asdict(item) for item in result.items],
    }
    path.write_text(json.dumps(payload, indent=2), encoding="utf-8")
    return path


def load_item_bank(json_path: str | Path) -> Dict[str, CalibratedItem]:
    """Load a versioned JSON item bank into a {question_id: CalibratedItem} dict."""
    path = Path(json_path)
    data = json.loads(path.read_text(encoding="utf-8"))
    return {
        row["question_id"]: CalibratedItem(
            question_id=row["question_id"],
            a=float(row["a"]),
            b=float(row["b"]),
            c=float(row["c"]),
            a_se=float(row["a_se"]),
            b_se=float(row["b_se"]),
            chapter=row.get("chapter", ""),
            order_index=int(row.get("order_index", 0)),
        )
        for row in data["items"]
    }
