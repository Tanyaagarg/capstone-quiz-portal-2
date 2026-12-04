import prisma from '../config/db';
import { buildLearningPath, Edge, LearningPathResult, MasteryInfo } from './learningPath';
import { getTopicMasteryMap, TopicMasteryValue } from './topicMasteryService';
import { rankQuizzes, CandidateQuiz, TopicState } from './quizRecommender';

/**
 * Learning paths over the knowledge graph, using each student's BKT mastery
 * (score-based fallback where there is no BKT yet).
 */

type TopicMeta = { name: string; chapter: string; diagnostic: boolean };

async function loadGraph() {
  const [edges, topics] = await Promise.all([
    prisma.topicPrerequisite.findMany({ select: { topicId: true, prerequisiteId: true } }),
    prisma.topic.findMany({ select: { id: true, name: true, chapter: { select: { name: true, kind: true } } } })
  ]);
  const meta = new Map<string, TopicMeta>(topics.map(t => [
    t.id,
    { name: t.name, chapter: t.chapter.name, diagnostic: t.chapter.kind === 'DIAGNOSTIC' }
  ]));
  return { edges: edges as Edge[], meta };
}

const pct = (v: number | null) => (v === null ? null : Math.round(v * 100));

function present(r: LearningPathResult, meta: Map<string, TopicMeta>) {
  const named = <T extends { topicId: string; mastery: number | null }>(x: T) => ({
    ...x,
    topicName: meta.get(x.topicId)?.name ?? x.topicId,
    chapterName: meta.get(x.topicId)?.chapter ?? '',
    masteryPercent: pct(x.mastery)
  });
  return {
    target: { topicId: r.targetId, topicName: meta.get(r.targetId)?.name ?? r.targetId, chapterName: meta.get(r.targetId)?.chapter ?? '' },
    readyForTarget: r.readyForTarget,
    weakestUpstream: r.weakestUpstream ? named(r.weakestUpstream) : null,
    path: r.path.map(named),
    upstream: r.upstream.map(named)
  };
}

export type LearningPathView = ReturnType<typeof present>;

export async function getLearningPath(userId: string, topicId: string): Promise<LearningPathView | null> {
  const [{ edges, meta }, mastery] = await Promise.all([loadGraph(), getTopicMasteryMap(userId)]);
  if (!meta.has(topicId)) return null;
  return present(buildLearningPath(topicId, edges, mastery), meta);
}

/**
 * What to study next. For every topic the student has worked on but not
 * mastered, find its learning path; the overall recommendation is the first
 * step of the path for the weakest such topic (often a prerequisite several
 * hops upstream rather than the topic itself).
 */
export async function getRecommendations(userId: string) {
  const [{ edges, meta }, mastery] = await Promise.all([loadGraph(), getTopicMasteryMap(userId)]);

  const open = [...mastery.entries()]
    // Diagnostic chapters (e.g. Gf) are cognitive tests, not curriculum to study.
    .filter(([id, m]) => meta.has(id) && !meta.get(id)!.diagnostic && m.status !== 'MASTERED')
    .sort((a, b) => a[1].value - b[1].value);

  const topics = open.map(([topicId, m]: [string, TopicMasteryValue]) => {
    const view = present(buildLearningPath(topicId, edges, mastery), meta);
    return {
      topicId,
      topicName: view.target.topicName,
      chapterName: view.target.chapterName,
      masteryPercent: pct(m.value),
      masterySource: m.source,
      status: m.status,
      weakestUpstream: view.weakestUpstream,
      nextStep: view.path[0]
    };
  });

  return { next: topics[0]?.nextStep ?? null, because: topics[0] ?? null, topics };
}

/**
 * Prerequisite statuses for the RAG tutor, now multi-hop: every topic up to
 * `maxDepth` hops upstream. The weakest upstream gap (the likely root cause)
 * comes first, then nearest-first, because the tutor uses the first weak
 * entries it receives.
 */
export async function getUpstreamPrerequisiteStatuses(
  topicId: string,
  masteryByTopic: Map<string, number>,
  maxDepth = 3
): Promise<{ topicId: string; name: string; mastery: number | null }[]> {
  const { edges, meta } = await loadGraph();
  const mastery = new Map<string, MasteryInfo>([...masteryByTopic].map(([id, value]) => [id, { value }]));
  const r = buildLearningPath(topicId, edges, mastery, maxDepth);
  const first = r.weakestUpstream?.reason === 'lowest_mastery' ? r.weakestUpstream.topicId : null;
  const ordered = [
    ...r.upstream.filter(u => u.topicId === first),
    ...r.upstream.filter(u => u.topicId !== first)
  ];
  return ordered.map(u => ({ topicId: u.topicId, name: meta.get(u.topicId)?.name ?? u.topicId, mastery: u.mastery }));
}

/**
 * Next quiz to take, ranked by IRT information at the student's θ times BKT
 * need, among topics that are not mastered and have no prerequisite gaps
 * (see quizRecommender for the scoring).
 */
export async function getNextQuizRecommendations(userId: string, limit = 3) {
  const [{ edges, meta }, mastery, user, quizzes] = await Promise.all([
    loadGraph(),
    getTopicMasteryMap(userId),
    prisma.user.findUnique({ where: { id: userId }, select: { theta: true, thetaSe: true } }),
    prisma.quiz.findMany({
      where: { isActive: true },
      select: {
        id: true, title: true, topicId: true, adaptive: true,
        questions: { select: { irtA: true, irtB: true, irtC: true } }
      }
    })
  ]);
  const theta = user?.theta ?? 0;

  const paths = new Map([...meta.keys()].map(id => [id, buildLearningPath(id, edges, mastery)]));

  // Topics the student has started but not mastered, and the gaps blocking them.
  const unblocks = new Map<string, string[]>();
  mastery.forEach((m, topicId) => {
    if (m.status === 'MASTERED' || !paths.has(topicId)) return;
    for (const step of paths.get(topicId)!.path) {
      if (step.role !== 'prerequisite') continue;
      const list = unblocks.get(step.topicId) || [];
      list.push(topicId);
      unblocks.set(step.topicId, list);
    }
  });

  const topics = new Map<string, TopicState>();
  for (const topicId of meta.keys()) {
    const m = mastery.get(topicId);
    topics.set(topicId, {
      pKnown: m ? m.value : null,
      mastered: m?.status === 'MASTERED',
      ready: paths.get(topicId)!.readyForTarget,
      unblocks: unblocks.get(topicId) || []
    });
  }

  // Diagnostic chapters (e.g. Gf) are cognitive tests, not curriculum: never recommended.
  const candidates: CandidateQuiz[] = quizzes.filter(q => meta.has(q.topicId) && !meta.get(q.topicId)!.diagnostic).map(q => ({
    quizId: q.id,
    topicId: q.topicId,
    adaptive: q.adaptive,
    items: q.questions
      .filter(x => typeof x.irtA === 'number' && typeof x.irtB === 'number' && x.irtA! > 0)
      .map(x => ({ a: x.irtA!, b: x.irtB!, c: x.irtC ?? 0.25 }))
  }));

  const quizById = new Map(quizzes.map(q => [q.id, q]));
  const ranked = rankQuizzes(theta, candidates, topics).slice(0, limit).map(r => {
    const q = quizById.get(r.quizId)!;
    const m = mastery.get(r.topicId);
    const needText = r.needSource === 'bkt'
      ? `${m?.source === 'bkt' ? 'BKT mastery' : 'Score-based mastery'} ${Math.round((1 - r.need) * 100)}%`
      : 'not assessed yet';
    const unblockText = r.unblocks.length
      ? `; it's a prerequisite gap for ${r.unblocks.map(id => meta.get(id)?.name ?? id).join(', ')}`
      : '';
    return {
      ...r,
      unblocks: r.unblocks.map(id => ({ topicId: id, topicName: meta.get(id)?.name ?? id })),
      quizTitle: q.title,
      adaptive: q.adaptive,
      topicName: meta.get(r.topicId)?.name ?? r.topicId,
      chapterName: meta.get(r.topicId)?.chapter ?? '',
      reason: `${needText}; at your level (θ = ${theta.toFixed(2)}) you'd expect about ${r.expectedCorrectPercent}% correct${unblockText}`
    };
  });

  return { theta: +theta.toFixed(3), thetaSe: user?.thetaSe ?? null, recommendations: ranked };
}
