"""Integration tests for Phase 2 + A1-A4 adaptive_service and /api/v1/adaptive/evaluate."""

from __future__ import annotations

import json
import math
import sys
from pathlib import Path

import pytest

_IRT_BKT_ROOT = Path(__file__).resolve().parent.parent.parent
_DEMO_UI = _IRT_BKT_ROOT / "bkt-engine" / "demo_ui"
if str(_IRT_BKT_ROOT) not in sys.path:
    sys.path.insert(0, str(_IRT_BKT_ROOT))
if str(_DEMO_UI) not in sys.path:
    sys.path.insert(0, str(_DEMO_UI))

from adaptive_service import (
    MASTERY_CUTOFF,
    PROGRESSING_CUTOFF,
    AnswerInput,
    classify_mastery,
    load_default_evaluator,
)
from adaptive_service.evaluator import DEFAULT_CLUSTER_PRIORS_PATH, poisson_binomial_cdf
from irt.cluster_priors import load_cluster_priors
from backend import AdaptiveAnswerSubmit, QuizEvaluationRequest, api_adaptive_evaluate


def test_default_evaluator_loads_calibrated_chc_bank() -> None:
    evaluator = load_default_evaluator()
    qid = "c6cf8958-6af8-42bb-81e0-aa8aabc009d3"
    assert qid in evaluator.item_bank
    a, b, c = evaluator.item_bank.get_tuple(qid)
    assert c == 0.25
    assert a > 0


def test_a1_full_chc_quiz_returns_four_domain_masteries() -> None:
    bank_path = _IRT_BKT_ROOT / "irt-engine" / "data" / "item_bank_chc_v1.json"
    items = json.loads(bank_path.read_text(encoding="utf-8"))["items"]
    evaluator = load_default_evaluator()

    # Simulate Node sending a single quiz-level topic_id for all 50 items
    answers = [
        AnswerInput(
            question_id=it["question_id"],
            topic_id="single-quiz-topic-uuid",
            is_correct=(i % 2 == 0),
        )
        for i, it in enumerate(items)
    ]
    res = evaluator.evaluate("u1", current_theta=0.0, answers=answers)
    assert {
        "Fluid Intelligence (Gf)",
        "Visual Processing (Gv)",
        "Working Memory (Gwm)",
        "Logical Reasoning",
    }.issubset(set(res.topic_masteries.keys()))
    assert res.n_uncalibrated == 0


def test_a3_theta_se_propagation_tightens_posterior() -> None:
    evaluator = load_default_evaluator()
    answers = [
        AnswerInput("c6cf8958-6af8-42bb-81e0-aa8aabc009d3", "Gf", True),
        AnswerInput("b95bb081-655c-4948-8e16-734658125947", "Gv", False),
    ]
    res_wide = evaluator.evaluate("u1", current_theta=0.8, answers=answers, current_theta_se=1.0)
    res_narrow = evaluator.evaluate("u1", current_theta=0.8, answers=answers, current_theta_se=0.25)

    # Narrower prior_se keeps posterior closer to prior mean and yields smaller SE
    assert res_narrow.theta_se < res_wide.theta_se
    assert abs(res_narrow.new_theta - 0.8) < abs(res_wide.new_theta - 0.8)


def test_a4_uncalibrated_questions_counted_and_all_uncalibrated_returns_unchanged() -> None:
    evaluator = load_default_evaluator()

    # All uncalibrated -> returns current_theta and current_theta_se unchanged
    res_all_uncal = evaluator.evaluate(
        "u1",
        current_theta=0.75,
        current_theta_se=0.42,
        answers=[AnswerInput("unknown-q-1", "topic-x", True)],
    )
    assert res_all_uncal.n_uncalibrated == 1
    assert res_all_uncal.new_theta == pytest.approx(0.75)
    assert res_all_uncal.theta_se == pytest.approx(0.42)

    # Fix 1: Adding 5 unknown "Gf" questions answered wrong must NOT change theta or Gf z-score
    bank_path = _IRT_BKT_ROOT / "irt-engine" / "data" / "item_bank_chc_v1.json"
    items = json.loads(bank_path.read_text(encoding="utf-8"))["items"]
    cal_answers = [
        AnswerInput(it["question_id"], it["chapter"], i % 2 == 0)
        for i, it in enumerate(items)
    ]
    res_clean = evaluator.evaluate("u1", current_theta=0.70, answers=cal_answers)

    unknown_wrong = [
        AnswerInput(f"unknown-gf-{j}", "Fluid Intelligence (Gf)", False)
        for j in range(5)
    ]
    res_with_unknown = evaluator.evaluate(
        "u1", current_theta=0.70, answers=cal_answers + unknown_wrong
    )
    assert res_with_unknown.n_uncalibrated == 5
    assert res_with_unknown.new_theta == pytest.approx(res_clean.new_theta)
    assert res_with_unknown.theta_se == pytest.approx(res_clean.theta_se)
    assert res_with_unknown.domain_z_scores == res_clean.domain_z_scores
    # Fix 3: 5-item Gwm is in untestable_domains, not domain_z_scores
    assert "Working Memory (Gwm)" in res_clean.untestable_domains
    assert "Working Memory (Gwm)" not in res_clean.domain_z_scores
    assert "Not enough items (<8)" in res_clean.gap_summary


def test_shared_mastery_cutoffs() -> None:
    assert classify_mastery(MASTERY_CUTOFF) == "MASTERED"
    assert classify_mastery(PROGRESSING_CUTOFF) == "PROGRESSING"
    assert classify_mastery(PROGRESSING_CUTOFF - 0.01) == "NEEDS_REVISION"


def test_fastapi_adaptive_evaluate_includes_theta_se_and_uncalibrated() -> None:
    req = QuizEvaluationRequest(
        user_id="stu-1",
        current_theta=0.2,
        current_theta_se=0.4,
        answers=[
            AdaptiveAnswerSubmit(
                question_id="c6cf8958-6af8-42bb-81e0-aa8aabc009d3",
                topic_id="fallback-topic",
                is_correct=True,
                time_spent=12000,
                answer_changes=1,
            )
        ],
    )
    body = api_adaptive_evaluate(req)
    assert body["user_id"] == "stu-1"
    assert "new_theta" in body
    assert "theta_se" in body
    assert "domain_z_scores" in body
    assert "possible_gaps" in body
    assert body["n_uncalibrated"] == 0
    assert "Fluid Intelligence (Gf)" in body["topic_masteries"]
    assert body["prerequisite_gaps"] != ["prerequisite_concept_placeholder"]


def test_b1_b2_criterion_cuts_and_gap_z_scores() -> None:
    bank_path = _IRT_BKT_ROOT / "irt-engine" / "data" / "item_bank_chc_v1.json"
    items = json.loads(bank_path.read_text(encoding="utf-8"))["items"]
    evaluator = load_default_evaluator()

    # B1 + Fix 2: overall_cut and domain_cuts are precomputed and criterion-referenced
    assert evaluator.overall_cut > 0.0
    assert {
        "Fluid Intelligence (Gf)",
        "Visual Processing (Gv)",
        "Working Memory (Gwm)",
        "Logical Reasoning",
    }.issubset(set(evaluator.domain_cuts.keys()))
    assert evaluator.domain_cuts["Visual Processing (Gv)"] > evaluator.domain_cuts["Logical Reasoning"]

    # B2 + Fix 1: Student gets all Gf items wrong (20 items) and all other items right
    answers = [
        AnswerInput(
            question_id=it["question_id"],
            topic_id=it["chapter"],
            is_correct=(it["chapter"] != "Fluid Intelligence (Gf)"),
        )
        for it in items
    ]
    res = evaluator.evaluate("u_gap", current_theta=0.0, answers=answers)
    assert "Fluid Intelligence (Gf)" in res.domain_z_scores
    assert res.domain_z_scores["Fluid Intelligence (Gf)"] < -1.645
    assert "Fluid Intelligence (Gf)" in res.prerequisite_gaps
    assert "Fluid Intelligence (Gf)" not in res.possible_gaps
    assert "Confirmed gap(s)" in res.gap_summary


def test_poisson_binomial_cdf_exact_and_no_evidence_wording() -> None:
    # Exact binomial(n=2, p=0.5): P(X <= 0) = 0.25, P(X <= 1) = 0.75, P(X <= 2) = 1.0
    assert poisson_binomial_cdf(0, [0.5, 0.5]) == pytest.approx(0.25)
    assert poisson_binomial_cdf(1, [0.5, 0.5]) == pytest.approx(0.75)
    assert poisson_binomial_cdf(2, [0.5, 0.5]) == pytest.approx(1.0)

    evaluator = load_default_evaluator()
    res_none = evaluator.evaluate(
        "u_ok",
        current_theta=0.0,
        answers=[AnswerInput("c6cf8958-6af8-42bb-81e0-aa8aabc009d3", "Gf", True)],
    )
    assert "No statistical evidence" in res_none.gap_summary


def test_average_profile_gets_neutral_prior_and_disabled_by_default() -> None:
    evaluator = load_default_evaluator()
    assert evaluator.cluster_priors is None

    m = load_cluster_priors(DEFAULT_CLUSTER_PRIORS_PATH)
    _, mu, sd = m.predict_prior(m.scaler_mean)
    assert abs(mu) < 0.15 and sd >= 0.6


def test_topic_mastery_uses_each_topics_own_answers() -> None:
    """Acing one domain and failing another must not give both the same mastery."""
    bank_path = _IRT_BKT_ROOT / "irt-engine" / "data" / "item_bank_chc_v1.json"
    items = json.loads(bank_path.read_text(encoding="utf-8"))["items"]
    by_ch: dict = {}
    for it in items:
        by_ch.setdefault(it["chapter"], []).append(it["question_id"])
    strong, weak = "Logical Reasoning", "Working Memory (Gwm)"
    answers = [AnswerInput(q, "quiz", True) for q in by_ch[strong]] + [
        AnswerInput(q, "quiz", False) for q in by_ch[weak]
    ]
    res = load_default_evaluator().evaluate("u1", current_theta=0.0, answers=answers)
    assert res.topic_masteries[strong] > 0.8
    assert res.topic_masteries[weak] < 0.2


def test_topic_mastery_lets_a_weak_student_master_a_topic() -> None:
    """A low stored theta must not cap mastery of a topic the student aced."""
    bank_path = _IRT_BKT_ROOT / "irt-engine" / "data" / "item_bank_chc_v1.json"
    items = json.loads(bank_path.read_text(encoding="utf-8"))["items"]
    qids = [it["question_id"] for it in items if it["chapter"] == "Logical Reasoning"]
    answers = [AnswerInput(q, "quiz", True) for q in qids]
    res = load_default_evaluator().evaluate("u1", current_theta=-1.5, current_theta_se=0.3, answers=answers)
    assert res.topic_masteries["Logical Reasoning"] > 0.6   # was 0.00 before the fix; 10 items, cut 0.62
