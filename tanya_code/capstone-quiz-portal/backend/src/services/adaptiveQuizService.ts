import prisma from '../config/db';
import { deleteQuizProgress } from '../config/redis';
import { AdaptiveService, CatItemPayload, CatStep } from './adaptiveService';
import { updateBktMastery } from './bktMasteryService';

/**
 * Adaptive quiz (computerised adaptive testing).
 *
 * Questions are served one at a time. After each answer the Python engine
 * re-estimates ability and picks the most informative unasked question, among
 * the top 3 for exposure control. Two kinds of student data feed the choice:
 *   - mastery of the topic: the student's answers to this topic's questions in
 *     earlier attempts set the starting ability estimate (falls back to the
 *     overall theta for a first attempt);
 *   - previously answered questions: this attempt's answers move the estimate
 *     after every question, and questions answered in earlier attempts are
 *     avoided while unseen ones remain.
 *
 * State lives in QuestionResponse rows: a row with selectedAnswer = null is
 * the question currently shown; answered rows are the history, in createdAt
 * order. Answers are final once submitted (standard for CAT), and the server
 * only accepts an answer for the question it actually served.
 *
 * Score: for adaptive attempts `score` is the IRT expected number correct on
 * the quiz's FULL question set at the final ability estimate. Every existing
 * "score / quiz question count" view (results, dashboard, analytics,
 * knowledge graph, tutor mastery) therefore stays meaningful and comparable
 * with fixed quizzes — raw % correct is not, because a CAT keeps every
 * student near ~60% correct by design.
 */

export const CAT_CONFIG = {
  minItems: 6,
  maxItems: 12,
  seTarget: 0.4,
  randomesque: 3
};

type QuestionRow = {
  id: string;
  text: string;
  optionA: string;
  optionB: string;
  optionC: string;
  optionD: string;
  imageUrl: string | null;
  correctAnswer: string;
  irtA: number | null;
  irtB: number | null;
  irtC: number | null;
  difficulty: string;
};

export interface TraceEntry {
  questionId: string;
  correct: boolean;
  theta: number;
  thetaSe: number;
  difficulty?: string;
  irtB?: number | null;
}

export interface AdaptiveState {
  done: boolean;
  question: PublicQuestion | null;
  answered: number;
  maxItems: number;
  minItems: number;
  // How the starting level was set (shown to the student as context)
  startSource?: string;     // "topic_history" | "overall"
  historyUsed?: number;     // earlier answers on this topic that were used
}

export type PublicQuestion = Omit<QuestionRow, 'correctAnswer' | 'irtA' | 'irtB' | 'irtC'>;

export class AdaptiveQuizError extends Error {
  constructor(message: string, public status = 400) {
    super(message);
  }
}

const publicQuestion = (q: QuestionRow): PublicQuestion => ({
  id: q.id,
  text: q.text,
  optionA: q.optionA,
  optionB: q.optionB,
  optionC: q.optionC,
  optionD: q.optionD,
  imageUrl: q.imageUrl,
  difficulty: q.difficulty
});

const hasParams = (q: QuestionRow) => typeof q.irtA === 'number' && typeof q.irtB === 'number';
const toCat = (q: QuestionRow): CatItemPayload => ({ questionId: q.id, irtA: q.irtA!, irtB: q.irtB!, irtC: q.irtC });

/** 3PL probability (logistic metric, no 1.7 — matches the Python engine). */
export function p3pl(theta: number, a: number, b: number, c: number): number {
  const z = Math.max(-35, Math.min(35, a * (theta - b)));
  return c + (1 - c) / (1 + Math.exp(-z));
}

/** IRT true score: expected number correct on `questions` at ability theta. */
export function expectedScore(theta: number, questions: QuestionRow[]): number {
  return questions.filter(hasParams).reduce((s, q) => s + p3pl(theta, q.irtA!, q.irtB!, q.irtC ?? 0.25), 0);
}

async function loadAttempt(attemptId: string) {
  const attempt = await prisma.quizAttempt.findUnique({
    where: { id: attemptId },
    include: {
      quiz: { include: { questions: true } },
      responses: { orderBy: { createdAt: 'asc' } },
      user: { select: { theta: true, thetaSe: true } }
    }
  });
  if (!attempt) throw new AdaptiveQuizError('Quiz attempt not found.', 404);
  return attempt;
}

type LoadedAttempt = Awaited<ReturnType<typeof loadAttempt>>;

function answeredPairs(attempt: LoadedAttempt) {
  const byId = new Map(attempt.quiz.questions.map(q => [q.id, q as QuestionRow]));
  return attempt.responses
    .filter(r => r.selectedAnswer !== null)
    .map(r => ({ question: byId.get(r.questionId)!, response: r }))
    .filter(x => x.question);
}

/**
 * The student's earlier answers on this quiz's topic (completed attempts,
 * any quiz on the topic), most recent 60 — their topic mastery in IRT form.
 */
async function topicHistory(attempt: LoadedAttempt) {
  const rows = await prisma.questionResponse.findMany({
    where: {
      selectedAnswer: { not: null },
      quizAttempt: { userId: attempt.userId, status: 'COMPLETED', id: { not: attempt.id }, quiz: { topicId: attempt.quiz.topicId } },
      question: { irtA: { not: null }, irtB: { not: null } }
    },
    orderBy: { createdAt: 'desc' },
    take: 60,
    include: { question: true }
  });
  return rows.map(r => ({ ...toCat(r.question as QuestionRow), isCorrect: r.selectedAnswer === r.question.correctAnswer }));
}

/**
 * Ask the engine for the next step. If the Python service is unreachable the
 * quiz still works: pick the unasked question whose difficulty is closest to
 * the student's stored ability, and stop at the maximum length.
 */
async function catStep(attempt: LoadedAttempt): Promise<CatStep> {
  const pool = (attempt.quiz.questions as QuestionRow[]).filter(hasParams);
  const answered = answeredPairs(attempt).filter(x => hasParams(x.question));
  const theta = attempt.user.theta ?? 0;
  const thetaSe = attempt.user.thetaSe ?? 1;
  const history = await topicHistory(attempt);
  try {
    return await AdaptiveService.nextCatItem({
      currentTheta: theta,
      currentThetaSe: thetaSe,
      answered: answered.map(x => ({ ...toCat(x.question), isCorrect: x.response.selectedAnswer === x.question.correctAnswer })),
      pool: pool.map(toCat),
      history,
      seenBefore: Array.from(new Set(history.map(h => h.questionId))),
      ...CAT_CONFIG
    });
  } catch (err) {
    console.warn('CAT engine unavailable, using closest-difficulty fallback:', (err as Error).message);
    const asked = new Set(attempt.responses.map(r => r.questionId));
    const remaining = pool.filter(q => !asked.has(q.id)).sort((x, y) => Math.abs(x.irtB! - theta) - Math.abs(y.irtB! - theta));
    const done = answered.length >= CAT_CONFIG.maxItems || remaining.length === 0;
    const seen = new Set(history.map(h => h.questionId));
    remaining.sort((x, y) => Number(seen.has(x.id)) - Number(seen.has(y.id)));
    return {
      theta, thetaSe, done, startSource: 'overall', historyUsed: 0,
      nextQuestionId: done ? null : remaining[0].id,
      reason: done ? 'max_items' : 'fallback',
      nAnswered: answered.length,
      expectedScore: expectedScore(theta, pool)
    };
  }
}

function stateOf(attempt: LoadedAttempt, question: QuestionRow | null, done: boolean, step?: CatStep): AdaptiveState {
  return {
    startSource: step?.startSource,
    historyUsed: step?.historyUsed,
    done,
    question: question ? publicQuestion(question) : null,
    answered: answeredPairs(attempt).length,
    maxItems: Math.min(CAT_CONFIG.maxItems, attempt.quiz.questions.filter(q => hasParams(q as QuestionRow)).length),
    minItems: CAT_CONFIG.minItems
  };
}

/** The question currently shown (resume), or choose and serve the next one. */
export async function currentAdaptiveState(attemptId: string): Promise<AdaptiveState> {
  const attempt = await loadAttempt(attemptId);
  const pending = attempt.responses.find(r => r.selectedAnswer === null);
  if (pending) {
    const q = attempt.quiz.questions.find(x => x.id === pending.questionId) as QuestionRow;
    return stateOf(attempt, q, false);
  }
  const step = await catStep(attempt);
  if (step.done || !step.nextQuestionId) return stateOf(attempt, null, true, step);
  await prisma.questionResponse.create({
    data: { quizAttemptId: attempt.id, questionId: step.nextQuestionId, selectedAnswer: null }
  });
  const q = attempt.quiz.questions.find(x => x.id === step.nextQuestionId) as QuestionRow;
  return stateOf(attempt, q, false, step);
}

/** Record the answer to the served question, update the trace, serve the next one. */
export async function answerAdaptiveQuestion(
  attemptId: string,
  userId: string,
  body: { questionId: string; selectedAnswer: string; timeSpent?: number; answerChanges?: number }
): Promise<AdaptiveState> {
  const sel = String(body.selectedAnswer || '').toUpperCase();
  if (!['A', 'B', 'C', 'D'].includes(sel)) throw new AdaptiveQuizError('Choose an option before continuing.');

  let attempt = await loadAttempt(attemptId);
  if (attempt.userId !== userId) throw new AdaptiveQuizError('Quiz attempt not found.', 404);
  if (!attempt.adaptive) throw new AdaptiveQuizError('This attempt is not adaptive.');
  if (attempt.status !== 'IN_PROGRESS') throw new AdaptiveQuizError('This quiz has already been submitted.');

  const pending = attempt.responses.find(r => r.selectedAnswer === null);
  if (!pending || pending.questionId !== body.questionId) {
    // Double submit or stale tab: tell the client what is current instead.
    throw new AdaptiveQuizError('That question is no longer the current one.', 409);
  }

  await prisma.questionResponse.update({
    where: { id: pending.id },
    data: {
      selectedAnswer: sel,
      timeSpent: Math.max(0, Math.round(body.timeSpent || 0)),
      answerChanges: Math.max(0, Math.round(body.answerChanges || 0))
    }
  });

  attempt = await loadAttempt(attemptId);
  const step = await catStep(attempt);

  const q = attempt.quiz.questions.find(x => x.id === body.questionId) as QuestionRow;
  const trace: TraceEntry[] = attempt.thetaTrace ? JSON.parse(attempt.thetaTrace) : [];
  trace.push({ questionId: q.id, correct: sel === q.correctAnswer, theta: step.theta, thetaSe: step.thetaSe, difficulty: q.difficulty, irtB: q.irtB });
  await prisma.quizAttempt.update({ where: { id: attemptId }, data: { thetaTrace: JSON.stringify(trace) } });

  if (step.done || !step.nextQuestionId) return stateOf(attempt, null, true, step);
  await prisma.questionResponse.create({
    data: { quizAttemptId: attempt.id, questionId: step.nextQuestionId, selectedAnswer: null }
  });
  const next = attempt.quiz.questions.find(x => x.id === step.nextQuestionId) as QuestionRow;
  return stateOf(attempt, next, false, step);
}

/**
 * Finish an adaptive attempt: drop the unanswered served question, update
 * theta from the answered questions, and store the IRT expected score.
 */
export async function submitAdaptiveAttempt(attemptId: string) {
  let attempt = await loadAttempt(attemptId);
  if (attempt.status === 'COMPLETED') return attempt;

  await prisma.questionResponse.deleteMany({ where: { quizAttemptId: attemptId, selectedAnswer: null } });
  attempt = await loadAttempt(attemptId);

  const answered = answeredPairs(attempt);
  const correct = answered.filter(x => x.response.selectedAnswer === x.question.correctAnswer).length;
  const allQuestions = attempt.quiz.questions as QuestionRow[];
  const topicId = attempt.quiz.topicId;

  const thetaBefore = attempt.user.theta ?? 0;
  const thetaSeBefore = attempt.user.thetaSe ?? 1;
  let thetaAfter = thetaBefore;
  let thetaSe = thetaSeBefore;
  let masteryProbability = 0.5;
  let prerequisiteGaps: string[] = [];
  let possibleGaps: string[] = [];
  let untestableDomains: string[] = [];
  let domainZScores: Record<string, number> = {};
  let gapSummary = '';
  let topicMasteries: Record<string, number> = {};
  let evaluated = false;

  if (answered.length > 0) {
    try {
      const ev = await AdaptiveService.evaluateQuiz({
        userId: attempt.userId,
        answers: answered.map(x => ({
          questionId: x.question.id,
          topicId,
          isCorrect: x.response.selectedAnswer === x.question.correctAnswer,
          timeSpent: x.response.timeSpent,
          answerChanges: x.response.answerChanges,
          irtA: x.question.irtA,
          irtB: x.question.irtB,
          irtC: x.question.irtC
        }))
      });
      thetaAfter = ev.newTheta;
      thetaSe = ev.thetaSe ?? thetaSe;
      masteryProbability = ev.masteryProbability;
      prerequisiteGaps = ev.prerequisiteGaps;
      possibleGaps = ev.possibleGaps || [];
      untestableDomains = ev.untestableDomains || [];
      domainZScores = ev.domainZScores || {};
      gapSummary = ev.gapSummary || '';
      topicMasteries = ev.topicMasteries || {};
      evaluated = true;
      await prisma.user.update({ where: { id: attempt.userId }, data: { theta: thetaAfter, thetaSe } });
    } catch (err) {
      console.warn('Adaptive evaluation failed; theta unchanged:', err);
    }
  }

  // BKT topic mastery over the answers in the order they were served.
  const bkt = await updateBktMastery({
    userId: attempt.userId,
    topicId,
    quizAttemptId: attemptId,
    thetaBefore,
    thetaSeBefore,
    answers: answered.map(x => ({
      questionId: x.question.id,
      isCorrect: x.response.selectedAnswer === x.question.correctAnswer,
      irtA: x.question.irtA,
      irtB: x.question.irtB,
      irtC: x.question.irtC,
      timeSpent: x.response.timeSpent
    }))
  });

  // Expected score on the whole quiz at the new ability. If the engine was
  // unreachable, fall back to the proportion correct scaled to the quiz size.
  const score = evaluated
    ? expectedScore(thetaAfter, allQuestions)
    : answered.length ? (correct / answered.length) * allQuestions.length : 0;

  const adaptiveUpdate = {
    thetaBefore: +thetaBefore.toFixed(3),
    thetaAfter: +thetaAfter.toFixed(3),
    thetaDelta: +(thetaAfter - thetaBefore).toFixed(3),
    masteryProbability: +masteryProbability.toFixed(3),
    prerequisiteGaps,
    possibleGaps,
    untestableDomains,
    domainZScores,
    gapSummary,
    topicMasteries,
    bkt,
    adaptive: true,
    itemsAnswered: answered.length,
    correctAnswered: correct,
    poolSize: allQuestions.length,
    estimatedScore: +score.toFixed(2)
  };

  const submittedAt = new Date();
  const timeSpent = Math.min(
    Math.round((submittedAt.getTime() - new Date(attempt.startedAt).getTime()) / 1000),
    attempt.quiz.duration + 10
  );
  const updated = await prisma.quizAttempt.update({
    where: { id: attemptId },
    data: {
      status: 'COMPLETED',
      submittedAt,
      timeSpent,
      score: +score.toFixed(2),
      evaluationJson: JSON.stringify(adaptiveUpdate)
    },
    include: { responses: true }
  });
  await deleteQuizProgress(attemptId).catch(() => undefined);
  return { ...updated, adaptiveUpdate };
}
