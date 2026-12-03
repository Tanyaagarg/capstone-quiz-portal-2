"""Unit tests for Phase 0 (chc_dataset.py) and Phase 1 (calibration.py)."""

from __future__ import annotations

import csv
from pathlib import Path

import numpy as np
import pytest

from irt.calibration import (
    CalibratedItem,
    estimate_theta_eap,
    fit_irt_mml,
    icc_3pl,
    load_item_bank,
    save_item_bank,
)
from irt.chc_dataset import CHCDataset, load_chc_dataset
from irt.theta import AnswerRecord


def _write_csv(path: Path, fieldnames: list[str], rows: list[dict[str, object]]) -> None:
    with path.open("w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=fieldnames)
        writer.writeheader()
        writer.writerows(rows)


def test_allowlist_rejects_forbidden_columns_in_strict_mode(tmp_path: Path) -> None:
    csv_path = tmp_path / "leaky.csv"
    _write_csv(
        csv_path,
        [
            "student_db_id",
            "question_id",
            "question_order_index",
            "chapter",
            "is_correct",
            "is_skipped",
            "theta",
            "irt_a",
        ],
        [
            {
                "student_db_id": "s1",
                "question_id": "q1",
                "question_order_index": 1,
                "chapter": "Gf",
                "is_correct": 1,
                "is_skipped": 0,
                "theta": 1.23,
                "irt_a": 1.5,
            }
        ],
    )

    with pytest.raises(ValueError, match="forbidden ground-truth columns"):
        load_chc_dataset(csv_path, require_clean_file=True)

    # Non-strict mode loads cleanly without exposing forbidden columns
    ds = load_chc_dataset(csv_path, require_clean_file=False)
    assert ds.n_students == 1
    assert ds.n_items == 1
    assert ds.response_matrix[0, 0] == 1.0


def test_skip_policy_wrong_vs_missing(tmp_path: Path) -> None:
    csv_path = tmp_path / "skips.csv"
    _write_csv(
        csv_path,
        ["student_db_id", "question_id", "question_order_index", "chapter", "is_correct", "is_skipped"],
        [
            {"student_db_id": "s1", "question_id": "q1", "question_order_index": 1, "chapter": "Gf", "is_correct": 1, "is_skipped": 0},
            {"student_db_id": "s1", "question_id": "q2", "question_order_index": 2, "chapter": "Gf", "is_correct": 0, "is_skipped": 1},
        ],
    )

    ds_wrong = load_chc_dataset(csv_path, skip_policy="wrong")
    assert ds_wrong.response_matrix[0, 1] == 0.0
    assert ds_wrong.n_skipped == 1

    ds_miss = load_chc_dataset(csv_path, skip_policy="missing")
    assert np.isnan(ds_miss.response_matrix[0, 1])
    assert ds_miss.n_skipped == 1


def test_mml_em_recovers_synthetic_3pl_and_roundtrips_json(tmp_path: Path) -> None:
    rng = np.random.default_rng(123)
    n_students, n_items = 120, 15
    theta_true = rng.normal(0.0, 1.0, size=n_students)
    a_true = rng.uniform(0.7, 2.0, size=n_items)
    b_true = np.linspace(-1.5, 1.5, n_items)
    c_true = 0.25

    probs = icc_3pl(theta_true[:, None], a_true[None, :], b_true[None, :], c_true)
    mat = (rng.random((n_students, n_items)) < probs).astype(np.float64)

    qids = tuple(f"q{j}" for j in range(n_items))
    sids = tuple(f"s{i}" for i in range(n_students))
    ds = CHCDataset(
        student_ids=sids,
        student_synthetic_ids={s: s for s in sids},
        question_ids=qids,
        question_chapters={q: "Gf" for q in qids},
        question_order={q: j + 1 for j, q in enumerate(qids)},
        response_matrix=mat,
        skip_policy="wrong",
        n_rows=n_students * n_items,
        n_skipped=0,
        source_path="synthetic",
    )

    res = fit_irt_mml(ds, c_fixed=0.25, max_iter=35)
    assert res.model_type == "3PL"
    assert res.n_items == n_items
    b_est = np.array([item.b for item in res.items])
    assert np.corrcoef(b_est, b_true)[0, 1] > 0.85
    assert all(item.a_se > 0 and item.b_se > 0 for item in res.items)

    bank_path = tmp_path / "bank.json"
    save_item_bank(res, bank_path)
    loaded = load_item_bank(bank_path)
    assert len(loaded) == n_items
    assert loaded["q0"].b == pytest.approx(res.items[0].b)


def test_eap_handles_extreme_patterns_and_prior_centering() -> None:
    bank = {
        "q1": CalibratedItem("q1", a=1.2, b=-1.0, c=0.25, a_se=0.1, b_se=0.1),
        "q2": CalibratedItem("q2", a=1.5, b=0.0, c=0.25, a_se=0.1, b_se=0.1),
        "q3": CalibratedItem("q3", a=1.3, b=1.0, c=0.25, a_se=0.1, b_se=0.1),
    }

    all_correct = [AnswerRecord("q1", True), AnswerRecord("q2", True), AnswerRecord("q3", True)]
    all_wrong = [AnswerRecord("q1", False), AnswerRecord("q2", False), AnswerRecord("q3", False)]

    eap_hi, _, post_hi = estimate_theta_eap(all_correct, bank)
    eap_lo, _, post_lo = estimate_theta_eap(all_wrong, bank)

    assert np.isfinite(eap_hi.theta) and eap_hi.theta > 0.0
    assert np.isfinite(eap_lo.theta) and eap_lo.theta < 0.0
    assert eap_hi.standard_error > 0.0
    assert np.sum(post_hi) == pytest.approx(1.0)
    assert np.sum(post_lo) == pytest.approx(1.0)

    # Centering prior on positive current_theta shifts estimate upward
    eap_shifted, _, _ = estimate_theta_eap(all_wrong, bank, prior_mean=1.5)
    assert eap_shifted.theta > eap_lo.theta


def test_chc_v1_artifact_exists_and_valid() -> None:
    artifact = Path(__file__).resolve().parent.parent / "data" / "item_bank_chc_v1.json"
    assert artifact.exists()
    bank = load_item_bank(artifact)
    assert len(bank) >= 50
    assert all(item.c == 0.25 and item.a > 0 and item.a_se > 0 and item.b_se > 0 for item in bank.values())
