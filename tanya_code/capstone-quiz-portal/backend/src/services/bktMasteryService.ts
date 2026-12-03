import axios from 'axios';
import { Prisma } from '@prisma/client';
import prisma from '../config/db';

/**
 * Per-student, per-topic BKT mastery.
 *
 * After a quiz attempt is completed (fixed or adaptive), the attempt's answers
 * are sent, in order, to the Python BKT engine together with the stored
 * P(known) for that student and topic. The engine seeds a first-time prior from
 * IRT (theta + item difficulties) and derives guess/slip/learn per item from
 * its IRT a/b/c. The result is stored in TopicMastery (current value) and
 * TopicMasteryEvent (one row per attempt, for mastery over time).
 *
 * Failure never blocks a quiz submission: if the engine is unreachable the
 * attempt completes and mastery is left unchanged.
 */

const PYTHON_FASTAPI_URL = process.env.PYTHON_FASTAPI_URL || process.env.ML_ENGINE_URL || 'http://127.0.0.1:8080';

export interface BktAnswer {
  questionId: string;
  isCorrect: boolean;
  irtA?: number | null;
  irtB?: number | null;
  irtC?: number | null;
  timeSpent?: number | null; // seconds
}

export interface BktUpdateInput {
  userId: string;
  topicId: string;
  quizAttemptId: string;
  thetaBefore: number; // ability before this attempt
  thetaSeBefore?: number | null;
  answers: BktAnswer[]; // in the order they were answered
}

export interface BktSummary {
  pKnownBefore: number;
  pKnown: number;
  status: string;
  isMastered: boolean;
  seededFromIrt: boolean;
  masteryThreshold: number;
}

interface BktEngineResponse {
  p_known_before: number;
  p_known: number;
  attempt_count: number;
  correct_count: number;
  is_mastered: boolean;
  status: string;
  seeded_from_irt: boolean;
  mastery_threshold: number;
  steps: unknown[];
}

export interface PrimaryConceptRef {
  conceptId: string;
  conceptCode: string;
}

export interface ConceptAnswerGroup {
  conceptId: string;
  conceptCode: string;
  answers: BktAnswer[];
}

export type BktPostFn = (url: string, body: unknown, config?: { timeout?: number }) => Promise<{ data: BktEngineResponse }>;

export interface ConceptMasteryStore {
  findPrimaryTags: (questionIds: string[]) => Promise<Array<{ questionId: string; concept: { id: string; code: string } }>>;
  findEvent: (quizAttemptId: string, conceptId: string) => Promise<{ id: string } | null>;
  findPrior: (userId: string, conceptId: string) => Promise<{ pKnown: number; attemptCount: number; correctCount: number } | null>;
  saveUpdate: (params: {
    userId: string;
    conceptId: string;
    quizAttemptId: string;
    pKnownBefore: number;
    pKnownAfter: number;
    attemptCount: number;
    correctCount: number;
    status: string;
    itemsAnswered: number;
    correctAnswers: number;
    seededFromIrt: boolean;
    stepsJson: string;
  }) => Promise<void>;
}

const defaultConceptStore: ConceptMasteryStore = {
  async findPrimaryTags(questionIds) {
    return prisma.questionConcept.findMany({
      where: { questionId: { in: questionIds }, isPrimary: true },
      include: { concept: { select: { id: true, code: true } } }
    });
  },
  async findEvent(quizAttemptId, conceptId) {
    return prisma.conceptMasteryEvent.findUnique({
      where: { quizAttemptId_conceptId: { quizAttemptId, conceptId } },
      select: { id: true }
    });
  },
  async findPrior(userId, conceptId) {
    return prisma.conceptMastery.findUnique({
      where: { userId_conceptId: { userId, conceptId } },
      select: { pKnown: true, attemptCount: true, correctCount: true }
    });
  },
  async saveUpdate(p) {
    await prisma.$transaction([
      prisma.conceptMastery.upsert({
        where: { userId_conceptId: { userId: p.userId, conceptId: p.conceptId } },
        create: {
          userId: p.userId,
          conceptId: p.conceptId,
          pKnown: p.pKnownAfter,
          attemptCount: p.attemptCount,
          correctCount: p.correctCount,
          status: p.status
        },
        update: {
          pKnown: p.pKnownAfter,
          attemptCount: p.attemptCount,
          correctCount: p.correctCount,
          status: p.status
        }
      }),
      prisma.conceptMasteryEvent.create({
        data: {
          userId: p.userId,
          conceptId: p.conceptId,
          quizAttemptId: p.quizAttemptId,
          pKnownBefore: p.pKnownBefore,
          pKnownAfter: p.pKnownAfter,
          itemsAnswered: p.itemsAnswered,
          correctAnswers: p.correctAnswers,
          seededFromIrt: p.seededFromIrt,
          stepsJson: p.stepsJson
        }
      })
    ]);
  }
};

const round = (x: number) => +x.toFixed(4);

/**
 * Group an attempt's answers by each question's primary concept, preserving
 * answer order. Untagged questions are skipped; each answer is counted once.
 */
export function groupAnswersByPrimaryConcept(
  answers: BktAnswer[],
  primaryByQuestionId: Map<string, PrimaryConceptRef>
): ConceptAnswerGroup[] {
  const groups = new Map<string, ConceptAnswerGroup>();
  for (const ans of answers) {
    const ref = primaryByQuestionId.get(ans.questionId);
    if (!ref) continue;
    let group = groups.get(ref.conceptId);
    if (!group) {
      group = { conceptId: ref.conceptId, conceptCode: ref.conceptCode, answers: [] };
      groups.set(ref.conceptId, group);
    }
    group.answers.push(ans);
  }
  return [...groups.values()];
}

function buildBktRequestBody(
  input: BktUpdateInput,
  topicOrConceptCode: string,
  answers: BktAnswer[],
  prior: { pKnown: number; attemptCount: number; correctCount: number } | null
) {
  return {
    user_id: input.userId,
    topic_id: topicOrConceptCode,
    theta: input.thetaBefore,
    theta_se: input.thetaSeBefore ?? null,
    prior: prior
      ? { p_known: prior.pKnown, attempt_count: prior.attemptCount, correct_count: prior.correctCount }
      : null,
    observations: answers.map(a => ({
      question_id: a.questionId,
      is_correct: a.isCorrect,
      irt_a: typeof a.irtA === 'number' ? a.irtA : null,
      irt_b: typeof a.irtB === 'number' ? a.irtB : null,
      irt_c: typeof a.irtC === 'number' ? a.irtC : null,
      time_spent: typeof a.timeSpent === 'number' && a.timeSpent > 0 ? a.timeSpent : null
    }))
  };
}

/**
 * Update per-concept BKT mastery for every primary concept touched by an attempt.
 * Safe to call on retries (at most one ConceptMasteryEvent per (attempt, concept)),
 * and failures never throw so quiz submission is never blocked.
 */
export async function updateConceptBktMastery(
  input: BktUpdateInput,
  postFn: BktPostFn = (url, body, cfg) => axios.post<BktEngineResponse>(url, body, cfg),
  store: ConceptMasteryStore = defaultConceptStore
): Promise<number> {
  if (input.answers.length === 0) return 0;

  const questionIds = [...new Set(input.answers.map(a => a.questionId))];
  const tags = await store.findPrimaryTags(questionIds);
  if (tags.length === 0) return 0;

  const primaryByQid = new Map<string, PrimaryConceptRef>(
    tags.map(t => [t.questionId, { conceptId: t.concept.id, conceptCode: t.concept.code }])
  );
  const groups = groupAnswersByPrimaryConcept(input.answers, primaryByQid);

  let updatedCount = 0;
  for (const group of groups) {
    const existing = await store.findEvent(input.quizAttemptId, group.conceptId);
    if (existing) continue;

    const prior = await store.findPrior(input.userId, group.conceptId);

    let result: BktEngineResponse;
    try {
      const { data } = await postFn(
        `${PYTHON_FASTAPI_URL}/api/v1/mastery/bkt-update`,
        buildBktRequestBody(input, group.conceptCode, group.answers, prior),
        { timeout: 30000 }
      );
      result = data;
    } catch (err) {
      console.warn(`Concept BKT update failed for ${group.conceptCode}; mastery unchanged:`, (err as Error).message);
      continue;
    }

    const nCorrect = group.answers.filter(a => a.isCorrect).length;
    try {
      await store.saveUpdate({
        userId: input.userId,
        conceptId: group.conceptId,
        quizAttemptId: input.quizAttemptId,
        pKnownBefore: result.p_known_before,
        pKnownAfter: result.p_known,
        attemptCount: result.attempt_count,
        correctCount: result.correct_count,
        status: result.status,
        itemsAnswered: group.answers.length,
        correctAnswers: nCorrect,
        seededFromIrt: result.seeded_from_irt,
        stepsJson: JSON.stringify(result.steps ?? [])
      });
      updatedCount++;
    } catch (err) {
      if (!(err instanceof Prisma.PrismaClientKnownRequestError && err.code === 'P2002')) {
        console.warn(`Concept BKT mastery could not be saved for ${group.conceptCode}:`, (err as Error).message);
      }
    }
  }
  return updatedCount;
}

export async function updateBktMastery(input: BktUpdateInput): Promise<BktSummary | null> {
  if (input.answers.length === 0) return null;

  // Already counted (e.g. a retried submit): never apply an attempt twice.
  const existing = await prisma.topicMasteryEvent.findUnique({
    where: { quizAttemptId_topicId: { quizAttemptId: input.quizAttemptId, topicId: input.topicId } }
  });
  if (existing) return null;

  const prior = await prisma.topicMastery.findUnique({
    where: { userId_topicId: { userId: input.userId, topicId: input.topicId } }
  });

  let result: BktEngineResponse;
  try {
    const { data } = await axios.post<BktEngineResponse>(`${PYTHON_FASTAPI_URL}/api/v1/mastery/bkt-update`, {
      user_id: input.userId,
      topic_id: input.topicId,
      theta: input.thetaBefore,
      theta_se: input.thetaSeBefore ?? null,
      prior: prior
        ? { p_known: prior.pKnown, attempt_count: prior.attemptCount, correct_count: prior.correctCount }
        : null,
      observations: input.answers.map(a => ({
        question_id: a.questionId,
        is_correct: a.isCorrect,
        irt_a: typeof a.irtA === 'number' ? a.irtA : null,
        irt_b: typeof a.irtB === 'number' ? a.irtB : null,
        irt_c: typeof a.irtC === 'number' ? a.irtC : null,
        time_spent: typeof a.timeSpent === 'number' && a.timeSpent > 0 ? a.timeSpent : null
      }))
    }, { timeout: 30000 });
    result = data;
  } catch (err) {
    console.warn('BKT mastery update failed; mastery unchanged:', (err as Error).message);
    return null;
  }

  const nCorrect = input.answers.filter(a => a.isCorrect).length;
  try {
    await prisma.$transaction([
      prisma.topicMastery.upsert({
        where: { userId_topicId: { userId: input.userId, topicId: input.topicId } },
        create: {
          userId: input.userId,
          topicId: input.topicId,
          pKnown: result.p_known,
          attemptCount: result.attempt_count,
          correctCount: result.correct_count,
          status: result.status
        },
        update: {
          pKnown: result.p_known,
          attemptCount: result.attempt_count,
          correctCount: result.correct_count,
          status: result.status
        }
      }),
      prisma.topicMasteryEvent.create({
        data: {
          userId: input.userId,
          topicId: input.topicId,
          quizAttemptId: input.quizAttemptId,
          pKnownBefore: result.p_known_before,
          pKnownAfter: result.p_known,
          itemsAnswered: input.answers.length,
          correctAnswers: nCorrect,
          seededFromIrt: result.seeded_from_irt,
          stepsJson: JSON.stringify(result.steps ?? [])
        }
      })
    ]);
  } catch (err) {
    // P2002: a concurrent submit of the same attempt won the race; it was counted once.
    if (!(err instanceof Prisma.PrismaClientKnownRequestError && err.code === 'P2002')) {
      console.warn('BKT mastery could not be saved; mastery unchanged:', (err as Error).message);
    }
    return null;
  }

  try {
    await updateConceptBktMastery(input);
  } catch (err) {
    console.warn('Concept BKT update failed; topic mastery preserved:', (err as Error).message);
  }

  return {
    pKnownBefore: round(result.p_known_before),
    pKnown: round(result.p_known),
    status: result.status,
    isMastered: result.is_mastered,
    seededFromIrt: result.seeded_from_irt,
    masteryThreshold: result.mastery_threshold
  };
}
