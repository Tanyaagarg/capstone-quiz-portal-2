import prisma from '../config/db';

/**
 * Builds the student-specific context the RAG tutor needs:
 * topic/chapter names (the Python side can't resolve portal UUIDs),
 * per-topic mastery, knowledge-graph prerequisite statuses, and chat history.
 */

export interface TopicContext {
  topicId: string | null;
  topicName: string;
  chapterName: string;
}

export interface PrerequisiteStatus {
  name: string;
  mastery: number | null; // 0–1, null = never assessed
}

export interface TopicAttempt {
  attempt_id: string;
  at: number;      // epoch seconds the attempt was submitted
  correct: number;
  total: number;
}

export interface ChatTurn {
  role: 'user' | 'assistant';
  content: string;
}

const UUID_RE = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i;

/** Resolve a topic UUID (or, for older callers, a chapter/topic name) to names. */
export async function getTopicContext(topicIdOrName?: string | null): Promise<TopicContext> {
  if (!topicIdOrName) return { topicId: null, topicName: '', chapterName: '' };

  if (UUID_RE.test(topicIdOrName)) {
    const topic = await prisma.topic.findUnique({
      where: { id: topicIdOrName },
      include: { chapter: true }
    });
    if (topic) return { topicId: topic.id, topicName: topic.name, chapterName: topic.chapter?.name || '' };
    return { topicId: null, topicName: '', chapterName: '' };
  }

  // Legacy callers pass a chapter name (e.g. TakeQuiz used quiz.topic.chapter.name).
  const chapter = await prisma.chapter.findFirst({ where: { name: topicIdOrName } });
  if (chapter) return { topicId: null, topicName: '', chapterName: chapter.name };
  return { topicId: null, topicName: topicIdOrName, chapterName: '' };
}

/** Score-based mastery (0–1) per topic from the student's completed quiz attempts. */
export async function getStudentTopicMastery(userId: string): Promise<Map<string, number>> {
  const attempts = await prisma.quizAttempt.findMany({
    where: { userId, status: 'COMPLETED' },
    include: { quiz: { include: { questions: { select: { id: true } } } } }
  });
  const scores = new Map<string, number[]>();
  for (const att of attempts) {
    const n = att.quiz.questions.length || 1;
    const frac = Math.max(0, Math.min(1, (att.score || 0) / n));
    const list = scores.get(att.quiz.topicId) || [];
    list.push(frac);
    scores.set(att.quiz.topicId, list);
  }
  const mastery = new Map<string, number>();
  scores.forEach((list, topicId) => {
    // Weight recent attempts more: exponential moving average in attempt order.
    let m = list[0];
    for (let i = 1; i < list.length; i++) m = 0.6 * list[i] + 0.4 * m;
    mastery.set(topicId, Math.round(m * 1000) / 1000);
  });
  return mastery;
}

/**
 * Walk TopicPrerequisite edges for `topicId` and attach the student's mastery
 * of each prerequisite (null when they have never been assessed on it).
 * The Python tutor decides which count as gaps.
 */
export async function getPrerequisiteStatuses(
  userId: string,
  topicId: string | null,
  masteryByTopic?: Map<string, number>
): Promise<PrerequisiteStatus[]> {
  if (!topicId) return [];
  const edges = await prisma.topicPrerequisite.findMany({
    where: { topicId },
    include: { prerequisite: true }
  });
  if (edges.length === 0) return [];
  const mastery = masteryByTopic || (await getStudentTopicMastery(userId));
  return edges.map(e => ({
    name: e.prerequisite.name,
    mastery: mastery.has(e.prerequisiteId) ? mastery.get(e.prerequisiteId)! : null
  }));
}

/** Epoch seconds an attempt was answered (submission time, else start). */
export function attemptTime(att: { submittedAt?: Date | null; startedAt: Date }): number {
  return Math.floor((att.submittedAt || att.startedAt).getTime() / 1000);
}

/**
 * The student's completed attempts on one topic, oldest first. The tutor uses
 * these to judge whether an earlier explanation helped (next attempt all
 * correct) or not (another mistake), even for attempts whose review was
 * never opened.
 */
export async function getTopicAttemptHistory(userId: string, topicId: string, limit = 20): Promise<TopicAttempt[]> {
  const attempts = await prisma.quizAttempt.findMany({
    where: { userId, status: 'COMPLETED', quiz: { topicId } },
    orderBy: { startedAt: 'desc' },
    take: limit,
    include: { responses: { select: { selectedAnswer: true, question: { select: { correctAnswer: true } } } } }
  });
  return attempts.reverse().map(att => {
    if (att.adaptive) {
      // An adaptive quiz keeps every student near ~60% correct by design, so
      // "all correct" never happens. Count the attempt as a success when the
      // IRT mastery it produced reached PROGRESSING (>= 0.5).
      let mastery = 0;
      try { mastery = JSON.parse(att.evaluationJson || '{}').masteryProbability ?? 0; } catch { /* keep 0 */ }
      const asked = att.responses.filter(r => r.selectedAnswer !== null).length;
      return { attempt_id: att.id, at: attemptTime(att), correct: mastery >= 0.5 ? 1 : 0, total: asked > 0 ? 1 : 0 };
    }
    return {
      attempt_id: att.id,
      at: attemptTime(att),
      correct: att.responses.filter(r => r.selectedAnswer === r.question.correctAnswer).length,
      total: att.responses.length
    };
  }).filter(a => a.total > 0);
}

/** Map topic IDs (e.g. IRT gap IDs) to topic names; unknown IDs are dropped. */
export async function topicIdsToNames(ids: string[]): Promise<string[]> {
  const uuids = ids.filter(id => UUID_RE.test(id));
  const names = ids.filter(id => !UUID_RE.test(id));
  if (uuids.length) {
    const topics = await prisma.topic.findMany({ where: { id: { in: uuids } }, select: { name: true } });
    names.push(...topics.map(t => t.name));
  }
  return Array.from(new Set(names));
}

/** Most recent chat turns, oldest first, for multi-turn context. */
export async function getRecentChat(userId: string, limit = 6, excludeId?: string): Promise<ChatTurn[]> {
  const rows = await prisma.aiChatMessage.findMany({
    where: { userId, ...(excludeId ? { NOT: { id: excludeId } } : {}) },
    orderBy: { createdAt: 'desc' },
    take: limit
  });
  return rows.reverse().map(r => ({
    role: r.sender === 'USER' ? 'user' : 'assistant',
    content: r.message
  }));
}

export function optionsOf(q: { optionA: string; optionB: string; optionC: string; optionD: string }) {
  return { A: q.optionA, B: q.optionB, C: q.optionC, D: q.optionD };
}
