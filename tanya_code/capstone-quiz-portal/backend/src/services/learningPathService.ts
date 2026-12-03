import prisma from '../config/db';
import { buildLearningPath, Edge, LearningPathResult, MasteryInfo } from './learningPath';
import { getTopicMasteryMap, TopicMasteryValue } from './topicMasteryService';

/**
 * Learning paths over the knowledge graph, using each student's BKT mastery
 * (score-based fallback where there is no BKT yet).
 */

type TopicMeta = { name: string; chapter: string };

async function loadGraph() {
  const [edges, topics] = await Promise.all([
    prisma.topicPrerequisite.findMany({ select: { topicId: true, prerequisiteId: true } }),
    prisma.topic.findMany({ select: { id: true, name: true, chapter: { select: { name: true } } } })
  ]);
  const meta = new Map<string, TopicMeta>(topics.map(t => [t.id, { name: t.name, chapter: t.chapter.name }]));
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
    .filter(([id, m]) => meta.has(id) && m.status !== 'MASTERED')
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
): Promise<{ name: string; mastery: number | null }[]> {
  const { edges, meta } = await loadGraph();
  const mastery = new Map<string, MasteryInfo>([...masteryByTopic].map(([id, value]) => [id, { value }]));
  const r = buildLearningPath(topicId, edges, mastery, maxDepth);
  const first = r.weakestUpstream?.reason === 'lowest_mastery' ? r.weakestUpstream.topicId : null;
  const ordered = [
    ...r.upstream.filter(u => u.topicId === first),
    ...r.upstream.filter(u => u.topicId !== first)
  ];
  return ordered.map(u => ({ name: meta.get(u.topicId)?.name ?? u.topicId, mastery: u.mastery }));
}
