import { test } from 'node:test';
import assert from 'node:assert/strict';
import {
  weakPrerequisites, recommendForQuestion, buildStudyPlan, youtubeSearchUrl,
  ConceptRef, RecommendationContext
} from '../src/services/studyRecommender';

const ohm: ConceptRef = { code: 'E13', name: "Ohm's law", ncertSection: '11.3' };
const res: ConceptRef = { code: 'E14', name: 'Resistance' };
const ctx = (over: Partial<RecommendationContext> = {}): RecommendationContext => ({
  topic: { id: 'T-elec', name: 'Electric Current', chapterName: 'Electricity' },
  prerequisites: [],
  practiceQuiz: { id: 'Q2', title: 'Electricity Practice', adaptive: true },
  ...over
});

test('weak prerequisites: below 60% only, weakest first, capped at two', () => {
  const r = weakPrerequisites([
    { topicId: 'a', name: 'A', mastery: 0.5 }, { topicId: 'b', name: 'B', mastery: 0.9 },
    { topicId: 'c', name: 'C', mastery: 0.2 }, { topicId: 'd', name: 'D', mastery: 0.4 }
  ]);
  assert.deepEqual(r.map(p => p.name), ['C', 'D']);
});

test('unassessed prerequisite is suggested only when nothing is known to be weak', () => {
  const none = weakPrerequisites([{ topicId: 'a', name: 'A', mastery: null }, { topicId: 'b', name: 'B', mastery: null }]);
  assert.deepEqual(none.map(p => p.name), ['A']);
  const weak = weakPrerequisites([{ topicId: 'a', name: 'A', mastery: null }, { topicId: 'b', name: 'B', mastery: 0.3 }]);
  assert.deepEqual(weak.map(p => p.name), ['B']);
});

test('links are ordered: prerequisite, notes, practice, video search', () => {
  const rec = recommendForQuestion({ questionId: 'q', concepts: [ohm] },
    ctx({ prerequisites: [{ topicId: 'T-pot', name: 'Potential Difference', mastery: 0.3 }] }));
  assert.deepEqual(rec.links.map(l => l.kind), ['prerequisite', 'notes', 'practice', 'video-search']);
  assert.equal(rec.links[0].to, '/student/study/T-pot');
  assert.match(rec.links[0].reason, /30%/);
  assert.equal(rec.links[1].to, '/student/study/T-elec');
  assert.match(rec.links[1].reason, /Ohm's law \(NCERT 11\.3\)/);
  assert.equal(rec.links[2].to, '/student/quiz/Q2');
});

test('every link has exactly one of in-app route or external address', () => {
  const rec = recommendForQuestion({ questionId: 'q', concepts: [ohm] }, ctx());
  for (const l of rec.links) assert.equal(Boolean(l.to) !== Boolean(l.href), true, l.title);
  const video = rec.links.find(l => l.kind === 'video-search')!;
  assert.ok(video.href!.startsWith('https://www.youtube.com/results?search_query='));
});

test('works with no concept tags: falls back to the topic', () => {
  const rec = recommendForQuestion({ questionId: 'q', concepts: [] }, ctx({ practiceQuiz: null }));
  assert.deepEqual(rec.links.map(l => l.kind), ['notes', 'video-search']);
  assert.match(rec.links[0].reason, /Electric Current/);
  assert.match(decodeURIComponent(rec.links[1].href!), /Electric Current class 10 physics/);
});

test('no topic id: no in-app notes link is invented', () => {
  const rec = recommendForQuestion({ questionId: 'q', concepts: [ohm] },
    ctx({ topic: { id: null, name: '', chapterName: '' }, practiceQuiz: null }));
  assert.ok(!rec.links.some(l => l.to));
});

test('video search query is URL-encoded', () => {
  assert.equal(youtubeSearchUrl("Ohm's law & more"), "https://www.youtube.com/results?search_query=Ohm's%20law%20%26%20more");
});

test('study plan: nothing wrong -> no plan', () => {
  assert.deepEqual(buildStudyPlan([], ctx()), []);
});

test('study plan orders prerequisites, most-missed concepts, then practice', () => {
  const wrong = [
    { questionId: '1', concepts: [ohm] }, { questionId: '2', concepts: [ohm, res] },
    { questionId: '3', concepts: [res] }, { questionId: '4', concepts: [ohm] }
  ];
  const plan = buildStudyPlan(wrong, ctx({ prerequisites: [{ topicId: 'T-pot', name: 'Potential Difference', mastery: 0.25 }] }));
  assert.equal(plan.length, 4);
  assert.match(plan[0].text, /Revise Potential Difference first/);
  assert.match(plan[1].text, /Ohm's law.*3 missed questions/);
  assert.match(plan[2].text, /Resistance.*2 missed questions/);
  assert.match(plan[3].text, /Electricity Practice/);
});

test('study plan without concept tags still points at the topic notes', () => {
  const plan = buildStudyPlan([{ questionId: '1', concepts: [] }], ctx({ practiceQuiz: null }));
  assert.equal(plan.length, 1);
  assert.match(plan[0].text, /Electric Current notes.*1 question\b/);
});
