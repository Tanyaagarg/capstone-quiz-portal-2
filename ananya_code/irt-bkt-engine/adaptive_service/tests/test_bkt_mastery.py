"""Unit tests for adaptive_service.bkt_mastery (portal per-topic BKT mastery)."""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

_IRT_BKT_ROOT = Path(__file__).resolve().parent.parent.parent
if str(_IRT_BKT_ROOT) not in sys.path:
    sys.path.insert(0, str(_IRT_BKT_ROOT))

from adaptive_service.bkt_mastery import (  # noqa: E402
    BktObservation,
    BktPrior,
    classify,
    update_topic_mastery,
)


def _obs(pattern, b=0.0, a=1.2, c=0.25, t=30.0):
    return [BktObservation(f"q{i}", ok, a, b, c, t) for i, ok in enumerate(pattern)]


def test_cold_start_is_seeded_from_irt_and_higher_for_higher_theta():
    low = update_topic_mastery(student_id="s", topic_id="t", theta=-1.5, observations=_obs([True]))
    high = update_topic_mastery(student_id="s", topic_id="t", theta=1.5, observations=_obs([True]))
    assert low.seeded_from_irt and high.seeded_from_irt
    assert high.p_known_before > low.p_known_before


def test_correct_raises_and_incorrect_lowers_p_known():
    up = update_topic_mastery(student_id="s", topic_id="t", theta=0.0, observations=_obs([True]))
    down = update_topic_mastery(student_id="s", topic_id="t", theta=0.0, observations=_obs([False]))
    assert up.p_known > up.p_known_before
    assert down.p_known < down.p_known_before


def test_steps_chain_and_counts_accumulate_from_prior():
    prior = BktPrior(p_known=0.4, attempt_count=5, correct_count=3)
    res = update_topic_mastery(
        student_id="s", topic_id="t", theta=0.0, prior=prior, observations=_obs([True, False, True])
    )
    assert not res.seeded_from_irt
    assert res.p_known_before == pytest.approx(0.4)
    assert res.attempt_count == 8 and res.correct_count == 5
    for prev, nxt in zip(res.steps, res.steps[1:]):
        assert nxt.p_known_before == pytest.approx(prev.p_known_after)
    assert res.steps[-1].p_known_after == pytest.approx(res.p_known)


def test_sustained_success_reaches_mastery():
    res = update_topic_mastery(student_id="s", topic_id="t", theta=0.0, observations=_obs([True] * 10))
    assert res.is_mastered and res.status == "MASTERED"


def test_items_without_irt_fall_back_to_default_parameters():
    obs = [BktObservation("q0", True), BktObservation("q1", False)]
    res = update_topic_mastery(student_id="s", topic_id="t", theta=0.0, observations=obs)
    assert not res.seeded_from_irt
    assert len(res.steps) == 2


def test_guess_and_slip_come_from_item_irt():
    easy = update_topic_mastery(student_id="s", topic_id="t", theta=0.0,
                                prior=BktPrior(0.5), observations=_obs([False], b=-2.0))
    hard = update_topic_mastery(student_id="s", topic_id="t", theta=0.0,
                                prior=BktPrior(0.5), observations=_obs([False], b=2.0))
    # at theta=0 a student rarely slips on an easy item
    assert easy.steps[0].p_slip < hard.steps[0].p_slip
    # the 3PL guessing floor c is respected
    assert easy.steps[0].p_guess >= 0.25 and hard.steps[0].p_guess >= 0.25


def test_classify_bands():
    assert classify(0.99) == "MASTERED"
    assert classify(0.6) == "PROGRESSING"
    assert classify(0.2) == "NEEDS_REVISION"


def test_a_student_who_knows_the_topic_can_still_miss_a_hard_item():
    # Emission follows the 3PL curve: on an item well above the student's
    # ability, slip is high, so a miss is weak evidence of not knowing.
    hard = update_topic_mastery(student_id="s", topic_id="t", theta=0.0,
                                prior=BktPrior(0.8), observations=_obs([False], b=2.5))
    easy = update_topic_mastery(student_id="s", topic_id="t", theta=0.0,
                                prior=BktPrior(0.8), observations=_obs([False], b=-2.5))
    assert hard.steps[0].p_slip > 0.35
    assert hard.p_known > easy.p_known


def test_no_learning_within_an_attempt():
    # Without learning mid-quiz, a run of wrong answers can only lower P(known).
    res = update_topic_mastery(student_id="s", topic_id="t", theta=0.0,
                               prior=BktPrior(0.5), observations=_obs([False] * 5))
    for st in res.steps:
        assert st.p_known_after < st.p_known_before
    # only the first step carries the learning since the previous attempt
    assert all(st.p_learn == 0.0 for st in res.steps[1:])


def test_learning_is_applied_once_between_attempts():
    res = update_topic_mastery(student_id="s", topic_id="t", theta=0.0,
                               prior=BktPrior(0.4, 5, 3), observations=_obs([True, True]))
    assert res.p_known_before == pytest.approx(0.4)        # stored value, as shown in history
    assert res.steps[0].p_known_before > 0.4               # plus learning since last attempt
    assert res.steps[0].p_learn > 0 and res.steps[1].p_learn == 0.0


def test_first_attempt_has_no_learning_step():
    res = update_topic_mastery(student_id="s", topic_id="t", theta=0.0, observations=_obs([True]))
    assert res.steps[0].p_known_before == pytest.approx(res.p_known_before)


def test_fast_correct_answer_on_a_hard_item_does_not_break_the_model():
    # The engine's fast-guess check would push P(G)+P(S) >= 1 here; it must be skipped.
    obs = [BktObservation("q", True, 1.5, 3.0, 0.25, 0.5)]
    res = update_topic_mastery(student_id="s", topic_id="t", theta=-1.0, prior=BktPrior(0.3), observations=obs)
    assert 0 < res.p_known < 1
