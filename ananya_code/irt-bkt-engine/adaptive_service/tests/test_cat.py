"""Unit tests for adaptive_service.cat (next-item selection and stopping rules)."""

from __future__ import annotations

import random
import sys
from pathlib import Path

import pytest

_IRT_BKT_ROOT = Path(__file__).resolve().parent.parent.parent
if str(_IRT_BKT_ROOT) not in sys.path:
    sys.path.insert(0, str(_IRT_BKT_ROOT))

from adaptive_service.cat import CatConfig, CatItem, expected_score, next_step  # noqa: E402
from irt.calibration import icc_3pl  # noqa: E402


def _pool(n: int = 22, a: float = 1.2) -> list[CatItem]:
    # b evenly spread over [-2, 2], like a topic quiz from easy to hard
    return [CatItem(f"q{i}", a, -2.0 + 4.0 * i / (n - 1), 0.25) for i in range(n)]


def _by_id(pool):
    return {it.question_id: it for it in pool}


def test_first_item_targets_stored_theta():
    pool = _pool()
    cfg = CatConfig(randomesque=1)
    for theta in (-1.5, 0.0, 1.5):
        step = next_step([], pool, current_theta=theta, current_theta_se=0.5, config=cfg)
        assert not step.done and step.n_answered == 0
        b = _by_id(pool)[step.next_question_id].b
        # 3PL information peaks slightly above b's theta (guessing), so allow a margin
        assert abs(b - theta) < 0.6


def test_estimate_moves_with_answers_and_next_item_follows():
    pool = _pool()
    items = _by_id(pool)
    cfg = CatConfig(randomesque=1)
    first = items[next_step([], pool, config=cfg).next_question_id]
    up = next_step([(first, True)], pool, config=cfg)
    down = next_step([(first, False)], pool, config=cfg)
    assert up.theta > 0 > down.theta
    assert items[up.next_question_id].b > items[down.next_question_id].b


def test_never_repeats_an_item():
    pool = _pool(10)
    items = _by_id(pool)
    rng = random.Random(1)
    answered = []
    for _ in range(10):
        step = next_step(answered, pool, config=CatConfig(min_items=99, max_items=99), rng=rng)
        if step.done:
            break
        assert step.next_question_id not in {it.question_id for it, _ in answered}
        answered.append((items[step.next_question_id], rng.random() < 0.5))
    assert len(answered) == 10
    assert next_step(answered, pool, config=CatConfig(min_items=99, max_items=99)).reason == "pool_exhausted"


def test_stops_at_max_items():
    pool = _pool()
    items = _by_id(pool)
    answered = [(items[f"q{i}"], i % 2 == 0) for i in range(5)]
    step = next_step(answered, pool, config=CatConfig(min_items=2, max_items=5, se_target=0.0))
    assert step.done and step.reason == "max_items" and step.next_question_id is None


def test_se_target_only_after_min_items():
    pool = _pool(40, a=2.5)  # very informative items → SE drops fast
    items = _by_id(pool)
    answered = [(items[f"q{i}"], i < 20) for i in range(14, 26)]
    loose = CatConfig(min_items=4, max_items=30, se_target=10.0)
    assert next_step(answered[:3], pool, config=loose).done is False      # below min_items
    assert next_step(answered[:4], pool, config=loose).reason == "se_target"


def test_randomesque_picks_among_top_k():
    pool = _pool()
    seen = set()
    for seed in range(40):
        step = next_step([], pool, config=CatConfig(randomesque=3), rng=random.Random(seed))
        assert step.next_question_id in step.candidates and len(step.candidates) == 3
        seen.add(step.next_question_id)
    assert len(seen) > 1  # exposure control: not always the same first item


def test_cat_recovers_ability_better_than_short_fixed_form():
    """Simulated students: 10 adaptive items vs the first 10 items of a fixed form."""
    pool = _pool(22)
    items = _by_id(pool)
    rng = random.Random(7)
    cfg = CatConfig(min_items=10, max_items=10, randomesque=1)
    err_cat, err_fixed = [], []
    for _ in range(150):
        true = rng.gauss(0, 1)
        answer = lambda it: rng.random() < float(icc_3pl(true, it.a, it.b, it.c))
        answered = []
        while True:
            step = next_step(answered, pool, config=cfg, rng=rng)
            if step.done:
                break
            it = items[step.next_question_id]
            answered.append((it, answer(it)))
        err_cat.append((step.theta - true) ** 2)
        fixed = [(it, answer(it)) for it in pool[::2][:10]]  # spread-out fixed form
        from adaptive_service.cat import estimate, prior_for
        est, _ = estimate(fixed, *prior_for(0.0, 1.0))
        err_fixed.append((est - true) ** 2)
    rmse = lambda e: (sum(e) / len(e)) ** 0.5
    assert rmse(err_cat) < rmse(err_fixed)


def test_expected_score_monotone_and_bounded():
    pool = _pool()
    lo, mid, hi = (expected_score(t, pool) for t in (-3.0, 0.0, 3.0))
    assert 0.25 * len(pool) <= lo < mid < hi <= len(pool)
    assert expected_score(0.0, pool) == pytest.approx(sum(float(icc_3pl(0.0, i.a, i.b, i.c)) for i in pool))


def test_topic_history_sets_starting_point():
    pool = _pool()
    items = _by_id(pool)
    strong = [(items[f"q{i}"], True) for i in range(10, 20)]    # got harder items right before
    weak = [(items[f"q{i}"], False) for i in range(0, 10)]      # missed easy items before
    cfg = CatConfig(randomesque=1)
    none = next_step([], pool, 0.0, 1.0, cfg)
    hi = next_step([], pool, 0.0, 1.0, cfg, history=strong)
    lo = next_step([], pool, 0.0, 1.0, cfg, history=weak)
    assert none.start_source == "overall" and hi.start_source == "topic_history" and hi.history_used == 10
    assert lo.start_theta < none.start_theta < hi.start_theta
    assert items[lo.next_question_id].b < items[none.next_question_id].b < items[hi.next_question_id].b


def test_avoids_questions_seen_in_earlier_attempts():
    pool = _pool(22)
    seen = [f"q{i}" for i in range(6, 16)]   # the middle of the pool, where a theta-0 CAT would start
    for seed in range(20):
        step = next_step([], pool, 0.0, 1.0, CatConfig(randomesque=3), rng=random.Random(seed), seen_before=seen)
        assert step.next_question_id not in seen
    # once everything unseen is used up, seen items are allowed again
    items = _by_id(pool)
    answered = [(items[f"q{i}"], True) for i in list(range(0, 6)) + list(range(16, 22))]
    step = next_step(answered, pool, 0.0, 1.0, CatConfig(min_items=99, max_items=99), seen_before=seen)
    assert step.next_question_id in seen
