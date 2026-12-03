import { test } from 'node:test';
import assert from 'node:assert/strict';
import { itemInformation, p3pl, rankQuizzes, CandidateQuiz, TopicState } from '../src/services/quizRecommender';

const items = (bs: number[], a = 1.2, c = 0.25) => bs.map(b => ({ a, b, c }));
const quiz = (quizId: string, topicId: string, bs: number[], adaptive = true): CandidateQuiz =>
  ({ quizId, topicId, adaptive, items: items(bs) });
const state = (pKnown: number | null, ready = true, mastered = false): TopicState => ({ pKnown, ready, mastered });

test('3PL information peaks near the item difficulty and respects the guessing floor', () => {
  const it = { a: 1.2, b: 0.5, c: 0.25 };
  assert.ok(itemInformation(0.6, it) > itemInformation(-2, it));
  assert.ok(itemInformation(0.6, it) > itemInformation(3, it));
  assert.ok(p3pl(-10, it) >= 0.25);
});

test('weaker BKT mastery ranks higher when the quizzes fit equally well', () => {
  const r = rankQuizzes(0, [quiz('q1', 'T1', [0, 0.2]), quiz('q2', 'T2', [0, 0.2])],
    new Map([['T1', state(0.8)], ['T2', state(0.2)]]));
  assert.deepEqual(r.map(x => x.quizId), ['q2', 'q1']);
  assert.equal(r[0].needSource, 'bkt');
});

test('with equal need, the quiz whose items suit the student\'s θ ranks higher', () => {
  const r = rankQuizzes(0, [quiz('far', 'T1', [3, 3.5]), quiz('near', 'T2', [0, 0.1])],
    new Map([['T1', state(0.4)], ['T2', state(0.4)]]));
  assert.equal(r[0].quizId, 'near');
  assert.equal(r[0].fit, 1);
  assert.ok(r[1].fit < 1);
});

test('mastered topics and topics with prerequisite gaps are not recommended', () => {
  const r = rankQuizzes(0, [quiz('m', 'M', [0]), quiz('blocked', 'B', [0]), quiz('ok', 'O', [0])],
    new Map([['M', state(0.97, true, true)], ['B', state(0.1, false)], ['O', state(0.5)]]));
  assert.deepEqual(r.map(x => x.quizId), ['ok']);
});

test('an unassessed topic uses the IRT prior as its need', () => {
  const r = rankQuizzes(2, [quiz('q', 'T', [-2, -1.5])], new Map([['T', state(null)]]));
  assert.equal(r[0].needSource, 'irt_prior');
  // a strong student on easy items: high expected score, so little need
  assert.ok(r[0].expectedCorrectPercent > 90);
  assert.ok(r[0].need < 0.1);
});

test('an adaptive quiz is judged by its most informative items only', () => {
  // the same 6 well-targeted items; the fixed quiz also carries 6 far-off ones
  const near = [0, 0.1, -0.1, 0.2, -0.2, 0.05];
  const cat: CandidateQuiz = { quizId: 'cat', topicId: 'A', adaptive: true, items: items([...near, 4, 4, 4, 4, 4, 4]) };
  const fixed: CandidateQuiz = { quizId: 'fixed', topicId: 'B', adaptive: false, items: items([...near, 4, 4, 4, 4, 4, 4]) };
  const r = rankQuizzes(0, [cat, fixed], new Map([['A', state(0.5)], ['B', state(0.5)]]));
  assert.equal(r[0].quizId, 'cat');
});

test('a known gap that blocks work in progress outranks an untouched topic', () => {
  const blocking = { ...state(0.35), unblocks: ['OHM'] };
  const r = rankQuizzes(-1.9, [quiz('gap', 'EC', [-1.5, -1.2]), quiz('new', 'MR', [-1.9, -1.8])],
    new Map([['EC', blocking], ['MR', state(null)]]));
  assert.equal(r[0].quizId, 'gap');
  assert.deepEqual(r[0].unblocks, ['OHM']);
});

test('no candidates → empty list', () => {
  assert.deepEqual(rankQuizzes(0, [], new Map()), []);
});
