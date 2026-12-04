import { test } from 'node:test';
import assert from 'node:assert/strict';
import {
  groupAnswersByPrimaryConcept,
  updateConceptBktMastery,
  type BktAnswer,
  type BktPostFn,
  type ConceptMasteryStore,
  type PrimaryConceptRef
} from '../src/services/bktMasteryService';

test('groupAnswersByPrimaryConcept groups in order and skips untagged questions', () => {
  const answers: BktAnswer[] = [
    { questionId: 'q1', isCorrect: true },
    { questionId: 'q_untagged', isCorrect: false },
    { questionId: 'q2', isCorrect: false },
    { questionId: 'q3', isCorrect: true }
  ];
  const primary = new Map<string, PrimaryConceptRef>([
    ['q1', { conceptId: 'c1', conceptCode: 'E02' }],
    ['q2', { conceptId: 'c2', conceptCode: 'E08' }],
    ['q3', { conceptId: 'c1', conceptCode: 'E02' }]
  ]);

  const groups = groupAnswersByPrimaryConcept(answers, primary);
  assert.equal(groups.length, 2);
  assert.equal(groups[0].conceptCode, 'E02');
  assert.deepEqual(groups[0].answers.map(a => a.questionId), ['q1', 'q3']);
  assert.equal(groups[1].conceptCode, 'E08');
  assert.deepEqual(groups[1].answers.map(a => a.questionId), ['q2']);
});

test('updateConceptBktMastery never double-counts a retried attempt', async () => {
  const events = new Set<string>();
  const mastery = new Map<string, { pKnown: number; attemptCount: number; correctCount: number }>();
  let engineCalls = 0;

  const store: ConceptMasteryStore = {
    async findPrimaryTags(qids) {
      return qids.map(qid => ({
        questionId: qid,
        concept: { id: qid === 'q1' ? 'c_e02' : 'c_e08', code: qid === 'q1' ? 'E02' : 'E08' }
      }));
    },
    async findEvent(attemptId, conceptId) {
      return events.has(`${attemptId}:${conceptId}`) ? { id: 'ev' } : null;
    },
    async findPrior(userId, conceptId) {
      return mastery.get(`${userId}:${conceptId}`) ?? null;
    },
    async saveUpdate(p) {
      events.add(`${p.quizAttemptId}:${p.conceptId}`);
      mastery.set(`${p.userId}:${p.conceptId}`, {
        pKnown: p.pKnownAfter,
        attemptCount: p.attemptCount,
        correctCount: p.correctCount
      });
    }
  };

  const postFn: BktPostFn = async (_url, body) => {
    engineCalls++;
    const req = body as { topic_id: string };
    assert.ok(req.topic_id === 'E02' || req.topic_id === 'E08');
    return {
      data: {
        p_known_before: 0.5,
        p_known: 0.78,
        attempt_count: 1,
        correct_count: 1,
        is_mastered: false,
        status: 'PROGRESSING',
        seeded_from_irt: true,
        mastery_threshold: 0.85,
        steps: []
      }
    };
  };

  const input = {
    userId: 'stu_1',
    topicId: 'topic_ec',
    quizAttemptId: 'att_1',
    thetaBefore: 0,
    answers: [
      { questionId: 'q1', isCorrect: true },
      { questionId: 'q2', isCorrect: true }
    ]
  };

  const first = await updateConceptBktMastery(input, postFn, store);
  assert.equal(first, 2);
  assert.equal(engineCalls, 2);

  // Retried submission of the same attempt must be a no-op
  const second = await updateConceptBktMastery(input, postFn, store);
  assert.equal(second, 0);
  assert.equal(engineCalls, 2);
});

test('updateConceptBktMastery swallows engine failures so submit is never blocked', async () => {
  const store: ConceptMasteryStore = {
    async findPrimaryTags() {
      return [{ questionId: 'q1', concept: { id: 'c_e02', code: 'E02' } }];
    },
    async findEvent() { return null; },
    async findPrior() { return null; },
    async saveUpdate() { throw new Error('should not be called'); }
  };
  const failingPost: BktPostFn = async () => { throw new Error('ECONNREFUSED'); };

  const count = await updateConceptBktMastery(
    { userId: 'stu_1', topicId: 't1', quizAttemptId: 'att_2', thetaBefore: 0, answers: [{ questionId: 'q1', isCorrect: true }] },
    failingPost,
    store
  );
  assert.equal(count, 0);
});
