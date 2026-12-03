/**
 * Multi-hop prerequisite reasoning over the topic knowledge graph.
 *
 * Pure functions (no database) so they can be unit-tested; learningPathService
 * loads the graph and mastery and calls these.
 *
 * Edges point from a prerequisite to the topic that needs it
 * (TopicPrerequisite.prerequisiteId -> TopicPrerequisite.topicId). For a target
 * topic we walk the edges backwards to collect every upstream topic, mark
 * which ones are gaps, pick the weakest one as the likely root cause, and
 * order the gaps prerequisites-first into a learning path ending at the target.
 */

/** Same cut the RAG tutor uses for a prerequisite gap (rag/config.py PREREQ_GAP_THRESHOLD). */
export const PREREQ_GAP_THRESHOLD = 0.6;

export interface Edge {
  topicId: string; // the topic that needs the prerequisite
  prerequisiteId: string;
}

export interface MasteryInfo {
  value: number; // 0–1
  source?: 'bkt' | 'score';
}

export interface UpstreamTopic {
  topicId: string;
  depth: number; // fewest hops from the target (1 = direct prerequisite)
  level: number; // most hops from the target; ordering key for the path
  mastery: number | null; // 0–1, null = never assessed
  masterySource: 'bkt' | 'score' | null;
  isGap: boolean; // never assessed, or mastery below PREREQ_GAP_THRESHOLD
}

export interface WeakestUpstream extends UpstreamTopic {
  reason: 'lowest_mastery' | 'not_assessed';
}

export interface PathStep {
  topicId: string;
  role: 'prerequisite' | 'target';
  mastery: number | null;
  reason: string;
}

export interface LearningPathResult {
  targetId: string;
  upstream: UpstreamTopic[]; // every topic upstream of the target, nearest first
  weakestUpstream: WeakestUpstream | null;
  path: PathStep[]; // gaps prerequisites-first, then the target
  readyForTarget: boolean; // no upstream gaps
}

export function prerequisitesIndex(edges: Edge[]): Map<string, string[]> {
  const idx = new Map<string, string[]>();
  for (const e of edges) {
    if (e.topicId === e.prerequisiteId) continue;
    const list = idx.get(e.topicId) || [];
    if (!list.includes(e.prerequisiteId)) list.push(e.prerequisiteId);
    idx.set(e.topicId, list);
  }
  return idx;
}

/**
 * Every topic upstream of `targetId` with its shortest (`depth`) and longest
 * (`level`) hop distance. Cycles in hand-written data are tolerated: a topic
 * on the current walk is never re-entered.
 */
export function upstreamDistances(
  targetId: string,
  prereqsOf: Map<string, string[]>,
  maxDepth = Infinity
): Map<string, { depth: number; level: number }> {
  const out = new Map<string, { depth: number; level: number }>();

  // Shortest hops: BFS.
  let frontier = [targetId];
  const seen = new Set([targetId]);
  for (let d = 1; frontier.length && d <= maxDepth; d++) {
    const next: string[] = [];
    for (const t of frontier) {
      for (const p of prereqsOf.get(t) || []) {
        if (seen.has(p)) continue;
        seen.add(p);
        out.set(p, { depth: d, level: d });
        next.push(p);
      }
    }
    frontier = next;
  }

  // Longest hops: DFS over simple paths (graphs here are tens of topics).
  const onPath = new Set([targetId]);
  const walk = (t: string, d: number) => {
    if (d >= maxDepth) return;
    for (const p of prereqsOf.get(t) || []) {
      if (onPath.has(p) || !out.has(p)) continue;
      const cur = out.get(p)!;
      if (d + 1 > cur.level) cur.level = d + 1;
      onPath.add(p);
      walk(p, d + 1);
      onPath.delete(p);
    }
  };
  walk(targetId, 0);
  return out;
}

export function isGap(m: MasteryInfo | undefined): boolean {
  return !m || m.value < PREREQ_GAP_THRESHOLD;
}

/**
 * The likely root cause among the gaps: the assessed gap with the lowest
 * mastery (ties → further upstream, i.e. more foundational). If no gap has
 * been assessed, the most foundational unassessed one.
 */
export function pickWeakest(upstream: UpstreamTopic[]): WeakestUpstream | null {
  const gaps = upstream.filter(u => u.isGap);
  const assessed = gaps.filter(u => u.mastery !== null);
  if (assessed.length) {
    const w = [...assessed].sort((a, b) => a.mastery! - b.mastery! || b.level - a.level)[0];
    return { ...w, reason: 'lowest_mastery' };
  }
  if (gaps.length) {
    const w = [...gaps].sort((a, b) => b.level - a.level || a.depth - b.depth)[0];
    return { ...w, reason: 'not_assessed' };
  }
  return null;
}

export function buildLearningPath(
  targetId: string,
  edges: Edge[],
  mastery: Map<string, MasteryInfo>,
  maxDepth = Infinity
): LearningPathResult {
  const dist = upstreamDistances(targetId, prerequisitesIndex(edges), maxDepth);

  const upstream: UpstreamTopic[] = [...dist.entries()].map(([topicId, { depth, level }]) => {
    const m = mastery.get(topicId);
    return {
      topicId,
      depth,
      level,
      mastery: m ? m.value : null,
      masterySource: m?.source ?? null,
      isGap: isGap(m)
    };
  });
  upstream.sort((a, b) => a.depth - b.depth || a.topicId.localeCompare(b.topicId));

  // A prerequisite is always strictly further upstream (higher level) than
  // every topic that depends on it, so descending level is a valid order.
  const gapSteps: PathStep[] = upstream
    .filter(u => u.isGap)
    // same level: known-weakest first, never-assessed after
    .sort((a, b) => b.level - a.level || (a.mastery ?? 2) - (b.mastery ?? 2))
    .map(u => ({
      topicId: u.topicId,
      role: 'prerequisite',
      mastery: u.mastery,
      reason: u.mastery === null
        ? 'not assessed yet'
        : `mastery ${Math.round(u.mastery * 100)}% is below ${Math.round(PREREQ_GAP_THRESHOLD * 100)}%`
    }));

  const t = mastery.get(targetId);
  const path: PathStep[] = [
    ...gapSteps,
    {
      topicId: targetId,
      role: 'target',
      mastery: t ? t.value : null,
      reason: gapSteps.length ? 'after its prerequisites' : 'prerequisites are in place'
    }
  ];

  return {
    targetId,
    upstream,
    weakestUpstream: pickWeakest(upstream),
    path,
    readyForTarget: gapSteps.length === 0
  };
}
