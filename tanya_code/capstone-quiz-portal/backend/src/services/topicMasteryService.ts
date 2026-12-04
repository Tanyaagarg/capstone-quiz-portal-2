import prisma from '../config/db';

/**
 * One place that answers "how well does this student know this topic?".
 *
 * Primary source: BKT P(known) from TopicMastery, written after every
 * completed attempt (see bktMasteryService). Topics a student attempted before
 * BKT was wired in, and that were never backfilled, fall back to a
 * score-based estimate (exponential moving average of attempt scores) so the
 * UI is never blank; `source` says which one a value came from.
 */

export type MasterySource = 'bkt' | 'score';
export type MasteryStatus = 'MASTERED' | 'PROGRESSING' | 'NEEDS_REVISION';

export interface TopicMasteryValue {
  value: number; // 0–1
  source: MasterySource;
  status: MasteryStatus;
  questionsAnswered?: number; // BKT only
}

// BKT uses the engine's own mastery threshold (bkt/config.py MASTERY_THRESHOLD);
// the score fallback keeps the portal's original 75 % / 40 % bands.
export const BKT_MASTERED = 0.95;
export const BKT_PROGRESSING = 0.5;
const SCORE_MASTERED = 0.75;
const SCORE_PROGRESSING = 0.4;

export function masteryStatus(value: number, source: MasterySource): MasteryStatus {
  const [hi, lo] = source === 'bkt' ? [BKT_MASTERED, BKT_PROGRESSING] : [SCORE_MASTERED, SCORE_PROGRESSING];
  if (value >= hi) return 'MASTERED';
  if (value >= lo) return 'PROGRESSING';
  return 'NEEDS_REVISION';
}

/** Graph/UI vocabulary for a status. */
export function graphStatus(m: TopicMasteryValue | undefined): 'mastered' | 'learning' | 'weak' | 'unknown' {
  if (!m) return 'unknown';
  return m.status === 'MASTERED' ? 'mastered' : m.status === 'PROGRESSING' ? 'learning' : 'weak';
}

export const toPercent = (v: number) => Math.round(v * 100);

type AttemptForScore = { quizId: string; topicId: string; score: number | null; nQuestions: number };

function scoreMastery(attempts: AttemptForScore[]): Map<string, number> {
  const byTopic = new Map<string, number[]>();
  for (const a of attempts) {
    const frac = Math.max(0, Math.min(1, (a.score || 0) / (a.nQuestions || 1)));
    const list = byTopic.get(a.topicId) || [];
    list.push(frac);
    byTopic.set(a.topicId, list);
  }
  const out = new Map<string, number>();
  byTopic.forEach((list, topicId) => {
    // Weight recent attempts more: exponential moving average in attempt order.
    let m = list[0];
    for (let i = 1; i < list.length; i++) m = 0.6 * list[i] + 0.4 * m;
    out.set(topicId, Math.round(m * 1000) / 1000);
  });
  return out;
}

async function completedAttemptsForScore(userId?: string) {
  const rows = await prisma.quizAttempt.findMany({
    where: { status: 'COMPLETED', ...(userId ? { userId } : {}) },
    orderBy: [{ submittedAt: 'asc' }, { startedAt: 'asc' }],
    select: {
      userId: true,
      quizId: true,
      score: true,
      quiz: { select: { topicId: true, _count: { select: { questions: true } } } }
    }
  });
  return rows.map(r => ({
    userId: r.userId,
    quizId: r.quizId,
    topicId: r.quiz.topicId,
    score: r.score,
    nQuestions: r.quiz._count.questions
  }));
}

/** Per-topic mastery for one student: BKT where available, else score-based. */
export async function getTopicMasteryMap(userId: string): Promise<Map<string, TopicMasteryValue>> {
  const [bktRows, attempts] = await Promise.all([
    prisma.topicMastery.findMany({ where: { userId } }),
    completedAttemptsForScore(userId)
  ]);

  const out = new Map<string, TopicMasteryValue>();
  for (const r of bktRows) {
    out.set(r.topicId, {
      value: r.pKnown,
      source: 'bkt',
      status: masteryStatus(r.pKnown, 'bkt'),
      questionsAnswered: r.attemptCount
    });
  }
  scoreMastery(attempts).forEach((v, topicId) => {
    if (!out.has(topicId)) out.set(topicId, { value: v, source: 'score', status: masteryStatus(v, 'score') });
  });
  return out;
}

/**
 * Class-wide mastery per topic: the mean over students of each student's
 * mastery value (BKT where they have it, else their score-based value).
 * `source` is 'bkt' when every contributing student has a BKT value.
 */
export async function getClassTopicMasteryMap(): Promise<Map<string, TopicMasteryValue & { students: number }>> {
  const [bktRows, attempts] = await Promise.all([
    prisma.topicMastery.findMany(),
    completedAttemptsForScore()
  ]);

  // userId -> topicId -> value
  const perStudent = new Map<string, Map<string, { v: number; s: MasterySource }>>();
  const put = (u: string, t: string, v: number, s: MasterySource) => {
    if (!perStudent.has(u)) perStudent.set(u, new Map());
    const m = perStudent.get(u)!;
    if (!m.has(t) || s === 'bkt') m.set(t, { v, s });
  };
  for (const r of bktRows) put(r.userId, r.topicId, r.pKnown, 'bkt');

  const attemptsByUser = new Map<string, AttemptForScore[]>();
  for (const a of attempts) {
    const list = attemptsByUser.get(a.userId) || [];
    list.push(a);
    attemptsByUser.set(a.userId, list);
  }
  attemptsByUser.forEach((list, userId) => {
    scoreMastery(list).forEach((v, topicId) => {
      if (!perStudent.get(userId)?.has(topicId)) put(userId, topicId, v, 'score');
    });
  });

  const agg = new Map<string, { sum: number; n: number; allBkt: boolean }>();
  perStudent.forEach(topics => {
    topics.forEach(({ v, s }, topicId) => {
      const a = agg.get(topicId) || { sum: 0, n: 0, allBkt: true };
      a.sum += v;
      a.n += 1;
      a.allBkt = a.allBkt && s === 'bkt';
      agg.set(topicId, a);
    });
  });

  const out = new Map<string, TopicMasteryValue & { students: number }>();
  agg.forEach(({ sum, n, allBkt }, topicId) => {
    const value = sum / n;
    const source: MasterySource = allBkt ? 'bkt' : 'score';
    out.set(topicId, { value, source, status: masteryStatus(value, source), students: n });
  });
  return out;
}

export interface MasteryPoint {
  at: string; // ISO time
  pKnown: number; // 0–1
  kind: 'start' | 'attempt'; // start = prior before the first attempt (IRT-seeded or stored)
  attemptId?: string;
  itemsAnswered?: number;
  correctAnswers?: number;
}

/**
 * BKT mastery over time for one student, one series per topic: the prior
 * before the first recorded attempt, then P(known) after each attempt.
 * Topics most recently updated come first.
 */
export async function getMasteryHistory(userId: string) {
  const events = await prisma.topicMasteryEvent.findMany({
    where: { userId },
    orderBy: { createdAt: 'asc' },
    include: {
      topic: { select: { name: true, chapter: { select: { name: true } } } },
      quizAttempt: { select: { submittedAt: true, startedAt: true } }
    }
  });

  const byTopic = new Map<string, { topicName: string; chapterName: string; points: MasteryPoint[]; seeded: boolean }>();
  for (const e of events) {
    const at = (e.quizAttempt.submittedAt || e.createdAt).toISOString();
    let t = byTopic.get(e.topicId);
    if (!t) {
      t = { topicName: e.topic.name, chapterName: e.topic.chapter.name, points: [], seeded: e.seededFromIrt };
      t.points.push({ at: (e.quizAttempt.startedAt || e.createdAt).toISOString(), pKnown: round4(e.pKnownBefore), kind: 'start' });
      byTopic.set(e.topicId, t);
    }
    t.points.push({
      at,
      pKnown: round4(e.pKnownAfter),
      kind: 'attempt',
      attemptId: e.quizAttemptId,
      itemsAnswered: e.itemsAnswered,
      correctAnswers: e.correctAnswers
    });
  }

  const topics = [...byTopic.entries()].map(([topicId, t]) => {
    const last = t.points[t.points.length - 1];
    return {
      topicId,
      topicName: t.topicName,
      chapterName: t.chapterName,
      startSeededFromIrt: t.seeded,
      current: last.pKnown,
      status: masteryStatus(last.pKnown, 'bkt'),
      lastUpdated: last.at,
      points: t.points
    };
  });
  topics.sort((a, b) => b.lastUpdated.localeCompare(a.lastUpdated));

  return { masteryThreshold: BKT_MASTERED, progressingThreshold: BKT_PROGRESSING, topics };
}

function round4(x: number) {
  return Math.round(x * 10000) / 10000;
}
