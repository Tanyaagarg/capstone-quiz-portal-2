import prisma from '../config/db';
import { getTopicMasteryMap } from './topicMasteryService';

/**
 * The concept layer for one topic: its concepts in teaching order (a concept
 * comes after the concepts it builds on), each with what it builds on. A
 * prerequisite from another topic carries that topic and, when a student is
 * given, the student's mastery of that topic (mastery is tracked per topic;
 * questions are not tagged with concepts).
 */
export async function getTopicConcepts(topicId: string, userId?: string) {
  const concepts = await prisma.concept.findMany({
    where: { topicId },
    include: {
      prerequisites: {
        include: { prerequisite: { include: { topic: { select: { id: true, name: true } } } } }
      }
    }
  });
  if (concepts.length === 0) return { topicId, concepts: [] };

  const [mastery, conceptMasteryRows] = userId
    ? await Promise.all([
        getTopicMasteryMap(userId),
        prisma.conceptMastery.findMany({
          where: { userId, conceptId: { in: concepts.map(c => c.id) } }
        })
      ])
    : [new Map(), []];
  const conceptMasteryById = new Map(conceptMasteryRows.map(m => [m.conceptId, m]));
  const ids = new Set(concepts.map(c => c.id));

  // Teaching order: topological over edges inside this topic, ties by code.
  const indeg = new Map(concepts.map(c => [c.id, 0]));
  const next = new Map<string, string[]>();
  for (const c of concepts) {
    for (const p of c.prerequisites) {
      if (!ids.has(p.prerequisiteId)) continue;
      indeg.set(c.id, indeg.get(c.id)! + 1);
      next.set(p.prerequisiteId, [...(next.get(p.prerequisiteId) || []), c.id]);
    }
  }
  const byId = new Map(concepts.map(c => [c.id, c]));
  const order: string[] = [];
  const ready = () => [...indeg.entries()].filter(([, d]) => d === 0).map(([id]) => id)
    .sort((a, b) => byId.get(a)!.code.localeCompare(byId.get(b)!.code, undefined, { numeric: true }));
  let queue = ready();
  while (queue.length) {
    const id = queue.shift()!;
    indeg.delete(id);
    order.push(id);
    for (const n of next.get(id) || []) indeg.set(n, indeg.get(n)! - 1);
    if (!queue.length) queue = ready();
  }
  order.push(...indeg.keys()); // any cycle members, so nothing is dropped

  return {
    topicId,
    concepts: order.map(id => {
      const c = byId.get(id)!;
      const cm = conceptMasteryById.get(id);
      return {
        code: c.code,
        name: c.name,
        ncertSection: c.ncertSection,
        description: c.description,
        formula: c.formula,
        unit: c.unit,
        bloomLevel: c.bloomLevel,
        difficultyLevel: c.difficultyLevel,
        conceptType: c.conceptType,
        misconception: c.misconception,
        masteryPercent: cm ? Math.round(cm.pKnown * 100) : null,
        masteryStatus: cm ? cm.status : null,
        attemptCount: cm ? cm.attemptCount : 0,
        buildsOn: c.prerequisites
          .sort((a, b) => a.prerequisite.code.localeCompare(b.prerequisite.code, undefined, { numeric: true }))
          .map(p => {
            const external = p.prerequisite.topicId !== topicId;
            const m = external ? mastery.get(p.prerequisite.topicId) : undefined;
            return {
              code: p.prerequisite.code,
              name: p.prerequisite.name,
              strength: p.strength,
              note: p.note,
              topicId: p.prerequisite.topic.id,
              topicName: p.prerequisite.topic.name,
              otherTopic: external,
              topicMasteryPercent: m ? Math.round(m.value * 100) : null
            };
          })
      };
    })
  };
}

/** The whole concept graph (nodes + edges), e.g. for a teacher view. */
export async function getConceptGraph() {
  const [concepts, edges] = await Promise.all([
    prisma.concept.findMany({ include: { topic: { select: { name: true, chapter: { select: { name: true } } } } } }),
    prisma.conceptPrerequisite.findMany({ include: { concept: { select: { code: true } }, prerequisite: { select: { code: true } } } })
  ]);
  return {
    nodes: concepts.map(c => ({
      code: c.code, name: c.name, topicId: c.topicId, topicName: c.topic.name,
      chapterName: c.topic.chapter.name, ncertSection: c.ncertSection, conceptType: c.conceptType
    })),
    edges: edges.map(e => ({ from: e.prerequisite.code, to: e.concept.code, strength: e.strength, note: e.note }))
  };
}
