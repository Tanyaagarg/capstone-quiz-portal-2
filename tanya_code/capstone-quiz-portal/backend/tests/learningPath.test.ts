import { test } from 'node:test';
import assert from 'node:assert/strict';
import {
  buildLearningPath,
  upstreamDistances,
  prerequisitesIndex,
  Edge,
  MasteryInfo
} from '../src/services/learningPath';

// A -> B -> D, A -> C -> D, and a shortcut A -> D (A is upstream of everything)
//   (edge "X -> Y" = X is a prerequisite of Y)
const edges: Edge[] = [
  { prerequisiteId: 'A', topicId: 'B' },
  { prerequisiteId: 'B', topicId: 'D' },
  { prerequisiteId: 'A', topicId: 'C' },
  { prerequisiteId: 'C', topicId: 'D' },
  { prerequisiteId: 'A', topicId: 'D' },
  { prerequisiteId: 'Z', topicId: 'A' }
];

const bkt = (value: number): MasteryInfo => ({ value, source: 'bkt' });

test('walks every hop upstream with shortest and longest distances', () => {
  const d = upstreamDistances('D', prerequisitesIndex(edges));
  assert.deepEqual([...d.keys()].sort(), ['A', 'B', 'C', 'Z']);
  assert.deepEqual(d.get('B'), { depth: 1, level: 1 });
  assert.deepEqual(d.get('A'), { depth: 1, level: 2 }); // direct, but also via B/C
  assert.deepEqual(d.get('Z'), { depth: 2, level: 3 });
});

test('maxDepth limits the walk', () => {
  const d = upstreamDistances('D', prerequisitesIndex(edges), 1);
  assert.deepEqual([...d.keys()].sort(), ['A', 'B', 'C']);
});

test('weakest upstream is the lowest assessed gap, even several hops away', () => {
  const m = new Map([['A', bkt(0.2)], ['B', bkt(0.9)], ['C', bkt(0.5)], ['Z', bkt(0.8)]]);
  const r = buildLearningPath('D', edges, m);
  assert.equal(r.weakestUpstream?.topicId, 'A');
  assert.equal(r.weakestUpstream?.reason, 'lowest_mastery');
  assert.equal(r.readyForTarget, false);
});

test('path lists gaps prerequisites-first and ends with the target', () => {
  const m = new Map([['A', bkt(0.2)], ['B', bkt(0.9)], ['C', bkt(0.5)]]); // Z never assessed
  const r = buildLearningPath('D', edges, m);
  assert.deepEqual(r.path.map(s => s.topicId), ['Z', 'A', 'C', 'D']);
  assert.equal(r.path.at(-1)?.role, 'target');
  // every prerequisite in the path appears before anything that needs it
  const pos = new Map(r.path.map((s, i) => [s.topicId, i]));
  for (const e of edges) {
    if (pos.has(e.prerequisiteId) && pos.has(e.topicId)) {
      assert.ok(pos.get(e.prerequisiteId)! < pos.get(e.topicId)!, `${e.prerequisiteId} before ${e.topicId}`);
    }
  }
});

test('with no assessed gaps, the most foundational unassessed topic is the root cause', () => {
  const m = new Map([['B', bkt(0.9)], ['C', bkt(0.9)]]);
  const r = buildLearningPath('D', edges, m);
  assert.equal(r.weakestUpstream?.topicId, 'Z');
  assert.equal(r.weakestUpstream?.reason, 'not_assessed');
});

test('all prerequisites secure → ready, path is just the target', () => {
  const m = new Map(['A', 'B', 'C', 'Z'].map(t => [t, bkt(0.97)] as [string, MasteryInfo]));
  const r = buildLearningPath('D', edges, m);
  assert.equal(r.readyForTarget, true);
  assert.equal(r.weakestUpstream, null);
  assert.deepEqual(r.path.map(s => s.topicId), ['D']);
});

test('cycles in hand-written edges do not loop forever', () => {
  const cyc: Edge[] = [
    { prerequisiteId: 'A', topicId: 'B' },
    { prerequisiteId: 'B', topicId: 'A' },
    { prerequisiteId: 'B', topicId: 'C' }
  ];
  const r = buildLearningPath('C', cyc, new Map());
  assert.deepEqual(r.upstream.map(u => u.topicId).sort(), ['A', 'B']);
});

test('at the same level, the known-weak topic comes before unassessed ones', () => {
  const e: Edge[] = [
    { prerequisiteId: 'P', topicId: 'T' },
    { prerequisiteId: 'Q', topicId: 'T' }
  ];
  const r = buildLearningPath('T', e, new Map([['Q', bkt(0.1)]]));
  assert.deepEqual(r.path.map(s => s.topicId), ['Q', 'P', 'T']);
});

test('topic with no prerequisites', () => {
  const r = buildLearningPath('Z', edges, new Map());
  assert.deepEqual(r.upstream, []);
  assert.equal(r.readyForTarget, true);
});
