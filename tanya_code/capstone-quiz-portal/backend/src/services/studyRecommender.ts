/**
 * Study recommendations for the quiz review ("what should I study next?").
 *
 * The RAG tutor explains WHY an answer was wrong. This module answers the
 * follow-up: WHAT to study for it. For every wrong answer it builds an ordered
 * list of links from content the portal already owns:
 *
 *   prerequisite  -> study page of a weak upstream topic (revise this first)
 *   notes         -> study page of the question's own topic
 *   practice      -> another quiz on the same topic
 *   video-search  -> a YouTube search for the concept (clearly a search, never
 *                    a guessed video URL, so it can't be a dead link)
 *
 * and a short, ordered study plan for the whole attempt.
 *
 * Pure functions only (no database, no network) so it is unit-testable; the
 * data is fetched by studyRecommendationService.ts.
 */

/** Same cut-off the Python tutor uses (PREREQ_GAP_THRESHOLD) for "weak". */
export const WEAK_PREREQ_THRESHOLD = 0.6;
const MAX_PREREQ_LINKS = 2;
const MAX_PLAN_STEPS = 5;

export interface ConceptRef {
  code: string;
  name: string;
  ncertSection?: string | null;
  formula?: string | null;
  misconception?: string | null;
}

export interface PrereqRef {
  topicId?: string;
  name: string;
  mastery: number | null; // 0–1, null = never assessed
}

export interface PracticeQuiz {
  id: string;
  title: string;
  adaptive: boolean;
}

export interface TopicRef {
  id: string | null;
  name: string;
  chapterName: string;
}

export interface WrongQuestion {
  questionId: string;
  concepts: ConceptRef[]; // primary concept first
}

export type StudyLinkKind = 'prerequisite' | 'notes' | 'practice' | 'video' | 'article' | 'video-search';

export interface StudyLink {
  kind: StudyLinkKind;
  title: string;
  reason: string;
  /** In-app route (open with the router). */
  to?: string;
  /** External address (open in a new tab). Exactly one of `to` / `href` is set. */
  href?: string;
}

export interface QuestionRecommendation {
  concepts: ConceptRef[];
  links: StudyLink[];
}

export interface StudyPlanStep {
  text: string;
  to?: string;
  href?: string;
}

export interface RecommendationContext {
  topic: TopicRef;
  prerequisites: PrereqRef[];
  practiceQuiz: PracticeQuiz | null;
}

const pct = (v: number) => Math.round(v * 100);

/**
 * Prerequisites worth sending the student to: those below the weak threshold,
 * weakest first. Only when there are none do we fall back to ONE never-assessed
 * prerequisite, since "not tested yet" is a softer signal than "tested and weak".
 */
export function weakPrerequisites(prereqs: PrereqRef[]): PrereqRef[] {
  const weak = prereqs
    .filter(p => p.mastery !== null && p.mastery < WEAK_PREREQ_THRESHOLD)
    .sort((a, b) => (a.mastery as number) - (b.mastery as number))
    .slice(0, MAX_PREREQ_LINKS);
  if (weak.length > 0) return weak;
  const unassessed = prereqs.find(p => p.mastery === null);
  return unassessed ? [unassessed] : [];
}

export function youtubeSearchUrl(query: string): string {
  return `https://www.youtube.com/results?search_query=${encodeURIComponent(query)}`;
}

const studyPath = (topicId: string) => `/student/study/${topicId}`;

function describeConcepts(concepts: ConceptRef[]): string {
  return concepts
    .map(c => (c.ncertSection ? `${c.name} (NCERT ${c.ncertSection})` : c.name))
    .join(', ');
}

/** What to look up outside the portal for a question: its main concept, else the topic. */
export function subjectOf(q: WrongQuestion, topic: TopicRef): string {
  return q.concepts[0]?.name || topic.name;
}

export interface FoundLink {
  kind: 'video' | 'article';
  title: string;
  creator: string;
  href: string;
}

/**
 * Swap the generic "search YouTube" link for real videos/articles. With nothing
 * found, the search link stays, so a missing API key or quota never leaves a gap.
 */
export function applyFoundResources(rec: QuestionRecommendation, found: FoundLink[]): QuestionRecommendation {
  if (found.length === 0) return rec;
  const real: StudyLink[] = found.map(f => ({
    kind: f.kind,
    title: f.title,
    reason: f.kind === 'video' ? `YouTube · ${f.creator}` : `Article · ${f.creator}`,
    href: f.href
  }));
  const links = rec.links.flatMap(l => (l.kind === 'video-search' ? real : [l]));
  return { ...rec, links };
}

/** Ordered study links for one wrongly answered question. */
export function recommendForQuestion(q: WrongQuestion, ctx: RecommendationContext): QuestionRecommendation {
  const links: StudyLink[] = [];
  const { topic } = ctx;

  // 1. Root cause first: a weak prerequisite explains many downstream mistakes.
  for (const p of weakPrerequisites(ctx.prerequisites)) {
    if (!p.topicId) continue;
    links.push({
      kind: 'prerequisite',
      title: `Revise first: ${p.name}`,
      reason: p.mastery === null
        ? `${topic.name} builds on this and you haven't been tested on it yet.`
        : `${topic.name} builds on this, and your mastery of it is ${pct(p.mastery)}%.`,
      to: studyPath(p.topicId)
    });
  }

  // 2. The topic's own notes, naming the concepts this question tested.
  if (topic.id) {
    links.push({
      kind: 'notes',
      title: `Study notes: ${topic.name}`,
      reason: q.concepts.length > 0
        ? `Covers ${describeConcepts(q.concepts)}.`
        : `Re-read the ${topic.name} notes, formulas and solved examples.`,
      to: studyPath(topic.id)
    });
  }

  // 3. Practice on the same topic.
  if (ctx.practiceQuiz) {
    links.push({
      kind: 'practice',
      title: `Practice: ${ctx.practiceQuiz.title}`,
      reason: `More ${ctx.practiceQuiz.adaptive ? 'adaptive ' : ''}questions on ${topic.name} to check the fix.`,
      to: `/student/quiz/${ctx.practiceQuiz.id}`
    });
  }

  // 4. Outside material, honestly labelled as a search. Replaced by real
  //    videos/articles when resourceFinder has them (see applyFoundResources).
  const subject = subjectOf(q, topic);
  if (subject) {
    links.push({
      kind: 'video-search',
      title: `Video lessons: ${subject}`,
      reason: 'Opens a YouTube search for this concept (Class 10 Physics).',
      href: youtubeSearchUrl(`${subject} class 10 physics NCERT`)
    });
  }

  return { concepts: q.concepts, links };
}

/**
 * Ordered plan for the whole attempt: weak prerequisites, then the concepts
 * missed most often, then practice. Empty when nothing was answered wrongly.
 */
export function buildStudyPlan(wrong: WrongQuestion[], ctx: RecommendationContext): StudyPlanStep[] {
  if (wrong.length === 0) return [];
  const steps: StudyPlanStep[] = [];
  const { topic } = ctx;

  for (const p of weakPrerequisites(ctx.prerequisites)) {
    if (!p.topicId) continue;
    steps.push({
      text: p.mastery === null
        ? `Revise ${p.name} first — ${topic.name} builds on it.`
        : `Revise ${p.name} first — your mastery is ${pct(p.mastery)}%.`,
      to: studyPath(p.topicId)
    });
  }

  // Concepts ranked by how many wrong answers they appear in (first seen wins ties).
  const counts = new Map<string, { concept: ConceptRef; n: number }>();
  for (const q of wrong) {
    for (const c of q.concepts) {
      const hit = counts.get(c.code);
      if (hit) hit.n += 1;
      else counts.set(c.code, { concept: c, n: 1 });
    }
  }
  const ranked = [...counts.values()].sort((a, b) => b.n - a.n).slice(0, 2);
  if (ranked.length > 0 && topic.id) {
    for (const { concept, n } of ranked) {
      const where = concept.ncertSection ? ` (NCERT ${concept.ncertSection})` : '';
      steps.push({
        text: `Re-read “${concept.name}”${where} — it was behind ${n} missed question${n === 1 ? '' : 's'}.`,
        to: studyPath(topic.id)
      });
    }
  } else if (topic.id) {
    steps.push({
      text: `Re-read the ${topic.name} notes — you missed ${wrong.length} question${wrong.length === 1 ? '' : 's'}.`,
      to: studyPath(topic.id)
    });
  }

  if (ctx.practiceQuiz) {
    steps.push({
      text: `Then take “${ctx.practiceQuiz.title}” to check it stuck.`,
      to: `/student/quiz/${ctx.practiceQuiz.id}`
    });
  }

  return steps.slice(0, MAX_PLAN_STEPS);
}
