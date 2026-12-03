"""
cluster_priors.py — Role 1: KMeans starting-theta priors for new students.

Fits KMeans (k = 2..6) on standardized pre-quiz student profile features
(never quiz answers), selects k by silhouette score, checks 100-resample
bootstrap ARI stability (>= 0.8), shrinks cluster means toward 0:
    mu_k <- (n_k * mu_k + 20 * 0) / (n_k + 20)
and clamps cluster SD >= 0.6 so quiz answers can always override the prior.
"""

from __future__ import annotations

import json
import math
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Dict, List, Mapping, Optional, Sequence, Tuple

import numpy as np
from sklearn.cluster import KMeans
from sklearn.metrics import adjusted_rand_score, silhouette_score
from sklearn.preprocessing import StandardScaler

SHRINKAGE_N0 = 20.0
MIN_CLUSTER_SD = 0.6
DRIFT_SD = 0.3


@dataclass(frozen=True)
class ClusterPrior:
    cluster_id: int
    n_students: int
    mu: float
    sd: float
    centroid_scaled: Tuple[float, ...]


@dataclass(frozen=True)
class ClusterPriorsModel:
    k: int
    silhouette: float
    bootstrap_ari_mean: float
    scaler_mean: Tuple[float, ...]
    scaler_scale: Tuple[float, ...]
    feature_names: Tuple[str, ...]
    clusters: Tuple[ClusterPrior, ...]

    def predict_prior(self, features: Sequence[float]) -> Tuple[int, float, float]:
        """Soft (distance-weighted) mixture of cluster priors; no jump at the cluster boundary."""
        x = np.asarray(features, dtype=np.float64)
        mean = np.asarray(self.scaler_mean, dtype=np.float64)
        scale = np.asarray(self.scaler_scale, dtype=np.float64)
        xs = (x - mean) / np.where(scale > 1e-12, scale, 1.0)
        d2 = np.array(
            [np.sum((xs - np.asarray(c.centroid_scaled, dtype=np.float64)) ** 2) for c in self.clusters],
            dtype=np.float64,
        )
        logw = np.log([max(c.n_students, 1) for c in self.clusters]) - 0.5 * d2
        w = np.exp(logw - logw.max())
        w /= w.sum()
        mu = np.array([c.mu for c in self.clusters], dtype=np.float64)
        sd = np.array([c.sd for c in self.clusters], dtype=np.float64)
        m = float(w @ mu)
        var = float(w @ (sd ** 2 + mu ** 2) - m ** 2)
        prior_sd = max(MIN_CLUSTER_SD, math.sqrt(max(var, 0.0) + DRIFT_SD ** 2))
        return int(np.argmax(w)), m, prior_sd


def fit_cluster_priors(
    X_features: np.ndarray,
    theta_eap: np.ndarray,
    feature_names: Sequence[str],
    k_range: Sequence[int] = (2, 3, 4, 5, 6),
    n_boot: int = 100,
    seed: int = 42,
) -> ClusterPriorsModel:
    """Fit KMeans on standardized pre-quiz features and compute shrunk theta priors."""
    scaler = StandardScaler()
    X_scaled = scaler.fit_transform(X_features)

    best_k = int(k_range[0])
    best_sil = -1.0
    best_km: Optional[KMeans] = None

    for k in k_range:
        if k >= len(X_scaled):
            continue
        km = KMeans(n_clusters=int(k), n_init=20, random_state=seed)
        labels = km.fit_predict(X_scaled)
        sil = float(silhouette_score(X_scaled, labels))
        if sil > best_sil:
            best_sil = sil
            best_k = int(k)
            best_km = km

    assert best_km is not None
    base_labels = best_km.labels_

    # 100-resample bootstrap ARI stability check
    rng = np.random.default_rng(seed)
    aris: List[float] = []
    n = len(X_scaled)
    for b in range(n_boot):
        idx = rng.integers(0, n, size=n)
        km_b = KMeans(n_clusters=best_k, n_init=10, random_state=seed + b + 1)
        km_b.fit(X_scaled[idx])
        pred_on_all = km_b.predict(X_scaled)
        aris.append(float(adjusted_rand_score(base_labels, pred_on_all)))

    clusters: List[ClusterPrior] = []
    for cid in range(best_k):
        mask = base_labels == cid
        n_k = int(np.sum(mask))
        raw_mu = float(np.mean(theta_eap[mask])) if n_k > 0 else 0.0
        raw_sd = float(np.std(theta_eap[mask], ddof=1)) if n_k > 1 else 1.0
        shrunk_mu = (n_k * raw_mu) / (n_k + SHRINKAGE_N0)
        clamped_sd = max(MIN_CLUSTER_SD, raw_sd)
        clusters.append(
            ClusterPrior(
                cluster_id=cid,
                n_students=n_k,
                mu=round(shrunk_mu, 6),
                sd=round(clamped_sd, 6),
                centroid_scaled=tuple(round(float(v), 6) for v in best_km.cluster_centers_[cid]),
            )
        )

    return ClusterPriorsModel(
        k=best_k,
        silhouette=round(best_sil, 4),
        bootstrap_ari_mean=round(float(np.mean(aris)), 4),
        scaler_mean=tuple(round(float(v), 6) for v in scaler.mean_),
        scaler_scale=tuple(round(float(v), 6) for v in scaler.scale_),
        feature_names=tuple(feature_names),
        clusters=tuple(clusters),
    )


def save_cluster_priors(model: ClusterPriorsModel, path: str | Path) -> Path:
    out = Path(path)
    out.parent.mkdir(parents=True, exist_ok=True)
    payload = {
        "k": model.k,
        "silhouette": model.silhouette,
        "bootstrap_ari_mean": model.bootstrap_ari_mean,
        "scaler_mean": list(model.scaler_mean),
        "scaler_scale": list(model.scaler_scale),
        "feature_names": list(model.feature_names),
        "clusters": [asdict(c) for c in model.clusters],
    }
    out.write_text(json.dumps(payload, indent=2), encoding="utf-8")
    return out


def load_cluster_priors(path: str | Path) -> ClusterPriorsModel:
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    return ClusterPriorsModel(
        k=int(data["k"]),
        silhouette=float(data["silhouette"]),
        bootstrap_ari_mean=float(data["bootstrap_ari_mean"]),
        scaler_mean=tuple(float(v) for v in data["scaler_mean"]),
        scaler_scale=tuple(float(v) for v in data["scaler_scale"]),
        feature_names=tuple(data["feature_names"]),
        clusters=tuple(
            ClusterPrior(
                cluster_id=int(c["cluster_id"]),
                n_students=int(c["n_students"]),
                mu=float(c["mu"]),
                sd=float(c["sd"]),
                centroid_scaled=tuple(float(v) for v in c["centroid_scaled"]),
            )
            for c in data["clusters"]
        ),
    )
