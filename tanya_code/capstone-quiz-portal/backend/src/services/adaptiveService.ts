import axios from 'axios';
import { offlineTutorAnswer } from './offlineTutor';
import prisma from '../config/db';
import type { PrerequisiteStatus, ChatTurn, TopicAttempt } from './tutorContextService';

const PYTHON_FASTAPI_URL = process.env.PYTHON_FASTAPI_URL || process.env.ML_ENGINE_URL || 'http://127.0.0.1:8080';

export interface EvaluationPayload {
  userId: string;
  questionId: string;
  topicId: string;
  isCorrect: boolean;
  timeSpent: number;
  answerChanges: number;
  irtA?: number | null;
  irtB?: number | null;
  irtC?: number | null;
}

export interface QuizEvaluationPayload {
  userId: string;
  answers: {
    questionId: string;
    topicId: string;
    isCorrect: boolean;
    timeSpent: number;
    answerChanges: number;
    irtA?: number | null;
    irtB?: number | null;
    irtC?: number | null;
  }[];
}

export interface DetailedEvaluationPayload {
  userId: string;
  questionText: string;
  selectedAnswer: string;
  correctAnswer: string;
  selectedAnswerText?: string;
  correctAnswerText?: string;
  isCorrect: boolean;
  currentTheta: number;
  masteryProbability: number;
  topicId?: string;
  prerequisiteGaps?: string[];
  // Added for personalised, grounded feedback
  topicName?: string;
  chapterName?: string;
  options?: Record<string, string>;
  thetaSe?: number;
  prerequisites?: PrerequisiteStatus[];
  // Explanation-approach history (lets the tutor change tack for a student
  // who is still getting this topic wrong after an earlier explanation)
  questionId?: string;
  attemptId?: string;
  attemptAt?: number;          // epoch seconds
  topicHistory?: TopicAttempt[];
}

export interface TutorAnswer {
  text: string;
  sources: any[];
  checkItem?: any;
  usedLlm?: boolean;
  approach?: string | null;
}

export interface GroundedExplanationPayload {
  userId: string;
  mode: 'chat' | 'hint';
  topicId?: string;
  topicName?: string;
  chapterName?: string;
  questionId?: string;
  questionText?: string;
  options?: Record<string, string>;
  correctAnswer?: string;   // private: keeps hints accurate, never shown
  userQuery?: string;
  hintLevel?: number;
  currentTheta: number;
  thetaSe?: number;
  masteryProbability: number;
  prerequisites?: PrerequisiteStatus[];
  history?: ChatTurn[];
}

export interface EvaluationResult {
  newTheta: number;
  thetaSe?: number;
  masteryProbability: number;
  masteryStatus: string;
  prerequisiteGaps: string[];
  possibleGaps?: string[];
  untestableDomains?: string[];
  domainZScores?: Record<string, number>;
  gapSummary?: string;
  topicMasteries?: Record<string, number>;
}

export interface CatItemPayload {
  questionId: string;
  irtA: number;
  irtB: number;
  irtC?: number | null;
}

export interface CatNextPayload {
  currentTheta: number;
  currentThetaSe: number;
  answered: (CatItemPayload & { isCorrect: boolean })[];
  pool: CatItemPayload[];
  history?: (CatItemPayload & { isCorrect: boolean })[];   // earlier answers on this topic
  seenBefore?: string[];                                    // question ids answered in earlier attempts
  minItems: number;
  maxItems: number;
  seTarget: number;
  randomesque: number;
}

export interface CatStep {
  theta: number;
  thetaSe: number;
  nextQuestionId: string | null;
  done: boolean;
  reason: string;
  nAnswered: number;
  expectedScore: number;
  startTheta?: number;
  startSource?: string;
  historyUsed?: number;
}

const catItem = (x: CatItemPayload) => ({
  question_id: x.questionId,
  irt_a: x.irtA,
  irt_b: x.irtB,
  ...(typeof x.irtC === 'number' ? { irt_c: x.irtC } : {})
});

export class AdaptiveService {
  /** CAT: running ability estimate + next question after each answer (throws if Python is down). */
  static async nextCatItem(payload: CatNextPayload): Promise<CatStep> {
    const { data } = await axios.post(`${PYTHON_FASTAPI_URL}/api/v1/adaptive/next-item`, {
      current_theta: payload.currentTheta,
      current_theta_se: payload.currentThetaSe,
      answered: payload.answered.map(a => ({ ...catItem(a), is_correct: a.isCorrect })),
      pool: payload.pool.map(catItem),
      history: (payload.history || []).map(a => ({ ...catItem(a), is_correct: a.isCorrect })),
      seen_before: payload.seenBefore || [],
      min_items: payload.minItems,
      max_items: payload.maxItems,
      se_target: payload.seTarget,
      randomesque: payload.randomesque
    }, { timeout: 15000 });
    return {
      theta: data.theta,
      thetaSe: data.theta_se,
      nextQuestionId: data.next_question_id ?? null,
      done: !!data.done,
      reason: data.reason,
      nAnswered: data.n_answered,
      expectedScore: data.expected_score,
      startTheta: data.start_theta,
      startSource: data.start_source,
      historyUsed: data.history_used
    };
  }

  static async evaluateAttempt(payload: EvaluationPayload): Promise<EvaluationResult> {
    let currentTheta = 0.0;
    let currentThetaSe = 1.0;

    try {
      const user = await prisma.user.findUnique({ where: { id: payload.userId } });
      currentTheta = user?.theta ?? 0.0;
      currentThetaSe = user?.thetaSe ?? 1.0;

      const response = await axios.post(`${PYTHON_FASTAPI_URL}/api/v1/adaptive/evaluate`, {
        user_id: payload.userId,
        current_theta: currentTheta,
        current_theta_se: currentThetaSe,
        answers: [
          {
            question_id: payload.questionId,
            topic_id: payload.topicId,
            is_correct: payload.isCorrect,
            time_spent: payload.timeSpent,
            answer_changes: payload.answerChanges,
            ...(typeof payload.irtA === 'number' ? { irt_a: payload.irtA } : {}),
            ...(typeof payload.irtB === 'number' ? { irt_b: payload.irtB } : {}),
            ...(typeof payload.irtC === 'number' ? { irt_c: payload.irtC } : {})
          }
        ]
      }, { timeout: 120000 });

      const newTheta = response.data.new_theta ?? currentTheta;
      const thetaSe = response.data.theta_se ?? currentThetaSe;
      const masteryProb = response.data.mastery_probability ?? (payload.isCorrect ? 0.85 : 0.45);
      const masteryStatus = response.data.mastery_status ?? (masteryProb >= 0.85 ? 'MASTERED' : masteryProb >= 0.5 ? 'PROGRESSING' : 'NEEDS_REVISION');

      return {
        newTheta,
        thetaSe,
        masteryProbability: masteryProb,
        masteryStatus,
        prerequisiteGaps: response.data.prerequisite_gaps || [],
        possibleGaps: response.data.possible_gaps || [],
        untestableDomains: response.data.untestable_domains || [],
        domainZScores: response.data.domain_z_scores || {},
        gapSummary: response.data.gap_summary || '',
        topicMasteries: response.data.topic_masteries || {}
      };
    } catch (err) {
      console.error('Python ML backend evaluation failed:', err);
      return {
        newTheta: currentTheta,
        thetaSe: currentThetaSe,
        masteryProbability: payload.isCorrect ? 0.8 : 0.2,
        masteryStatus: 'PROGRESSING',
        prerequisiteGaps: []
      };
    }
  }

  static async evaluateQuiz(payload: QuizEvaluationPayload): Promise<EvaluationResult> {
    try {
      const user = await prisma.user.findUnique({ where: { id: payload.userId } });
      const currentTheta = user?.theta ?? 0.0;
      const currentThetaSe = user?.thetaSe ?? 1.0;

      const snakeCaseAnswers = payload.answers.map(ans => ({
        question_id: ans.questionId,
        topic_id: ans.topicId,
        is_correct: ans.isCorrect,
        time_spent: ans.timeSpent,
        answer_changes: ans.answerChanges,
        ...(typeof ans.irtA === 'number' ? { irt_a: ans.irtA } : {}),
        ...(typeof ans.irtB === 'number' ? { irt_b: ans.irtB } : {}),
        ...(typeof ans.irtC === 'number' ? { irt_c: ans.irtC } : {})
      }));

      const response = await axios.post(`${PYTHON_FASTAPI_URL}/api/v1/adaptive/evaluate`, {
        user_id: payload.userId,
        current_theta: currentTheta,
        current_theta_se: currentThetaSe,
        answers: snakeCaseAnswers
      }, { timeout: 120000 });

      const newTheta = response.data.new_theta ?? currentTheta;
      const thetaSe = response.data.theta_se ?? currentThetaSe;
      const masteryProb = response.data.mastery_probability ?? 0.5;
      const masteryStatus = response.data.mastery_status ?? (masteryProb >= 0.85 ? 'MASTERED' : masteryProb >= 0.5 ? 'PROGRESSING' : 'NEEDS_REVISION');

      return {
        newTheta,
        thetaSe,
        masteryProbability: masteryProb,
        masteryStatus,
        prerequisiteGaps: response.data.prerequisite_gaps || [],
        possibleGaps: response.data.possible_gaps || [],
        untestableDomains: response.data.untestable_domains || [],
        domainZScores: response.data.domain_z_scores || {},
        gapSummary: response.data.gap_summary || '',
        topicMasteries: response.data.topic_masteries || {}
      };
    } catch (err) {
      console.error('Python ML backend quiz evaluation failed:', err);
      throw err; // quizService already catches this and keeps thetaBefore
    }
  }

  static async getDetailedEvaluation(payload: DetailedEvaluationPayload): Promise<TutorAnswer> {
    try {
      const response = await axios.post(`${PYTHON_FASTAPI_URL}/api/v1/tutor/evaluate-answer`, {
        user_id: payload.userId,
        question_text: payload.questionText,
        selected_answer: payload.selectedAnswer,
        correct_answer: payload.correctAnswer,
        is_correct: payload.isCorrect,
        current_theta: payload.currentTheta,
        theta_se: payload.thetaSe,
        mastery_probability: payload.masteryProbability,
        topic_id: payload.topicId || 'generic',
        topic_name: payload.topicName || '',
        chapter_name: payload.chapterName || '',
        options: payload.options || {},
        prerequisites: payload.prerequisites || [],
        prerequisite_gaps: payload.prerequisiteGaps || [],
        question_id: payload.questionId || '',
        attempt_id: payload.attemptId || '',
        attempt_at: payload.attemptAt,
        topic_history: payload.topicHistory || []
      }, { timeout: 180000 });

      return {
        text: response.data.evaluation,
        sources: response.data.sources || [],
        checkItem: response.data.check_item || null,
        usedLlm: response.data.used_llm,
        approach: response.data.approach ?? null
      };
    } catch (err) {
      console.error('Python ML backend detailed evaluation failed:', err);
      const opt = payload.options?.[payload.correctAnswer];
      const label = opt ? `${payload.correctAnswer}) ${opt}` : payload.correctAnswer;
      return {
        text: payload.isCorrect
          ? `Correct — **${label}**.`
          : `The correct answer is **${label}**. Review this topic and try a similar question.`,
        sources: [],
        usedLlm: false
      };
    }
  }

  static async getGroundedExplanation(payload: GroundedExplanationPayload): Promise<TutorAnswer> {
    try {
      const response = await axios.post(`${PYTHON_FASTAPI_URL}/api/v1/tutor/grounded-explain`, {
        user_id: payload.userId,
        mode: payload.mode,
        topic_id: payload.topicId || '',
        topic_name: payload.topicName || '',
        chapter_name: payload.chapterName || '',
        question_id: payload.questionId || '',
        question_text: payload.questionText || '',
        options: payload.options || {},
        correct_answer: payload.correctAnswer || '',
        user_query: payload.userQuery || '',
        hint_level: payload.hintLevel || 1,
        current_theta: payload.currentTheta,
        theta_se: payload.thetaSe,
        mastery_probability: payload.masteryProbability,
        prerequisites: payload.prerequisites || [],
        history: payload.history || []
      }, { timeout: 180000 });

      return {
        text: response.data.hint || 'Here is a hint based on your query.',
        sources: response.data.sources || [],
        checkItem: response.data.check_item || null,
        usedLlm: response.data.used_llm
      };
    } catch (err) {
      console.error('Python ML backend hint generation failed; answering from study notes:', (err as Error).message);
      return offlineTutorAnswer(payload);
    }
  }
}
