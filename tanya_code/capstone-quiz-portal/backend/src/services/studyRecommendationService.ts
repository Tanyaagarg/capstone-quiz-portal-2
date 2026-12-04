import prisma from '../config/db';
import {
  ConceptRef,
  PracticeQuiz,
  PrereqRef,
  QuestionRecommendation,
  StudyPlanStep,
  TopicRef,
  applyFoundResources,
  buildStudyPlan,
  recommendForQuestion,
  subjectOf
} from './studyRecommender';
import { findResources } from './resourceFinder';

// Each distinct concept costs up to two API calls (cached for a week), so only
// the first few weak concepts get real links; the rest keep the search link.
const MAX_LOOKUPS = 4;
const LOOKUP_BUDGET_MS = 5000;

export interface AttemptRecommendations {
  recommendations: Record<string, QuestionRecommendation>; // by question id (wrong answers only)
  studyPlan: StudyPlanStep[];
}

const EMPTY: AttemptRecommendations = { recommendations: {}, studyPlan: [] };

/**
 * Another active quiz on the same topic to practise on. Prefers a quiz other
 * than the one just taken, and an adaptive one (it homes in on the weak spot).
 */
async function findPracticeQuiz(topicId: string, currentQuizId: string): Promise<PracticeQuiz | null> {
  const quizzes = await prisma.quiz.findMany({
    where: { topicId, isActive: true },
    select: { id: true, title: true, adaptive: true },
    orderBy: { createdAt: 'asc' }
  });
  const others = quizzes.filter(q => q.id !== currentQuizId);
  const pool = others.length > 0 ? others : quizzes;
  return pool.find(q => q.adaptive) ?? pool[0] ?? null;
}

/**
 * Study recommendations for the wrongly answered questions of one attempt.
 * Never throws: the AI explanations on the page must still show if this fails.
 */
export async function buildAttemptRecommendations(args: {
  wrongQuestionIds: string[];
  topic: TopicRef;
  prerequisites: PrereqRef[];
  quizId: string;
}): Promise<AttemptRecommendations> {
  const { wrongQuestionIds, topic, prerequisites, quizId } = args;
  if (wrongQuestionIds.length === 0) return EMPTY;

  try {
    const [tags, practiceQuiz] = await Promise.all([
      prisma.questionConcept.findMany({
        where: { questionId: { in: wrongQuestionIds } },
        include: { concept: true },
        orderBy: { isPrimary: 'desc' }
      }),
      topic.id ? findPracticeQuiz(topic.id, quizId) : Promise.resolve(null)
    ]);

    const conceptsByQuestion = new Map<string, ConceptRef[]>();
    for (const t of tags) {
      const list = conceptsByQuestion.get(t.questionId) ?? [];
      list.push({
        code: t.concept.code,
        name: t.concept.name,
        ncertSection: t.concept.ncertSection,
        formula: t.concept.formula,
        misconception: t.concept.misconception
      });
      conceptsByQuestion.set(t.questionId, list);
    }

    const ctx = { topic, prerequisites, practiceQuiz };
    const wrong = wrongQuestionIds.map(questionId => ({
      questionId,
      concepts: conceptsByQuestion.get(questionId) ?? []
    }));

    const recommendations: Record<string, QuestionRecommendation> = {};
    for (const q of wrong) recommendations[q.questionId] = recommendForQuestion(q, ctx);

    // Real videos/articles for the weak concepts (best effort, time-boxed).
    const subjects = [...new Set(wrong.map(q => subjectOf(q, topic)).filter(Boolean))].slice(0, MAX_LOOKUPS);
    const found = new Map<string, Awaited<ReturnType<typeof findResources>>>();
    await Promise.race([
      Promise.all(subjects.map(async s => {
        found.set(s, await findResources(`${s} class 10 physics NCERT`));
      })),
      new Promise(resolve => setTimeout(resolve, LOOKUP_BUDGET_MS))
    ]);
    for (const q of wrong) {
      recommendations[q.questionId] = applyFoundResources(
        recommendations[q.questionId], found.get(subjectOf(q, topic)) ?? []
      );
    }

    return { recommendations, studyPlan: buildStudyPlan(wrong, ctx) };
  } catch (err) {
    console.warn('Could not build study recommendations:', err);
    return EMPTY;
  }
}
