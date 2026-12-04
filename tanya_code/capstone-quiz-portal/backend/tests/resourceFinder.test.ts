import { test } from 'node:test';
import assert from 'node:assert/strict';
import { parseYouTube, parseCse, findResources, clearResourceCache } from '../src/services/resourceFinder';
import { applyFoundResources, recommendForQuestion } from '../src/services/studyRecommender';

const yt = (id: string, title: string, channel: string) => ({ id: { videoId: id }, snippet: { title, channelTitle: channel } });

test('YouTube: keeps real ids, one per channel, decodes entities, caps at two', () => {
  const r = parseYouTube({ items: [
    yt('abcdefghijk', 'Ohm&#39;s Law &amp; Resistance', 'Physics Wallah'),
    yt('bbbbbbbbbbb', 'Same channel again', 'Physics Wallah'),
    { id: {}, snippet: { title: 'a channel result', channelTitle: 'X' } },
    yt('too-short', 'bad id', 'Y'),
    yt('ccccccccccc', 'Electricity', 'Khan Academy India'),
    yt('ddddddddddd', 'Third', 'Z')
  ] });
  assert.deepEqual(r.map(x => x.href), ['https://www.youtube.com/watch?v=abcdefghijk', 'https://www.youtube.com/watch?v=ccccccccccc']);
  assert.equal(r[0].title, "Ohm's Law & Resistance");
});

test('CSE: https only, no PDFs or YouTube, hostname as creator', () => {
  const r = parseCse({ items: [
    { title: 'http page', link: 'http://a.com/x' },
    { title: 'a pdf', link: 'https://a.com/x.pdf' },
    { title: 'yt', link: 'https://www.youtube.com/watch?v=abcdefghijk' },
    { title: 'Ohm&#39;s law', link: 'https://www.khanacademy.org/science/ohms-law' },
    { title: 'junk', link: 'not a url' }
  ] });
  assert.equal(r.length, 1);
  assert.equal(r[0].creator, 'khanacademy.org');
  assert.equal(r[0].title, "Ohm's law");
});

test('findResources: no keys -> nothing, no HTTP calls', async () => {
  clearResourceCache();
  delete process.env.YOUTUBE_API_KEY; delete process.env.GOOGLE_CSE_KEY; delete process.env.GOOGLE_CSE_ID;
  let calls = 0;
  const r = await findResources('q', { get: async () => { calls++; return { data: {} }; } });
  assert.deepEqual(r, []); assert.equal(calls, 0);
});

test('findResources: caches per query; API failure returns [] and is not retried at once', async () => {
  clearResourceCache();
  process.env.YOUTUBE_API_KEY = 'k';
  let calls = 0;
  const ok = { get: async () => { calls++; return { data: { items: [yt('abcdefghijk', 'T', 'C')] } }; } };
  assert.equal((await findResources('ohm', ok)).length, 1);
  assert.equal((await findResources('ohm', ok)).length, 1);
  assert.equal(calls, 1);

  let failCalls = 0;
  const bad = { get: async () => { failCalls++; throw new Error('quota'); } };
  assert.deepEqual(await findResources('lens', bad), []);
  assert.deepEqual(await findResources('lens', bad), []);
  assert.equal(failCalls, 1);
  delete process.env.YOUTUBE_API_KEY;
});

test('applyFoundResources swaps the search link for real ones, in place; no results keeps search', () => {
  const rec = recommendForQuestion({ questionId: 'q', concepts: [{ code: 'E1', name: "Ohm's law" }] },
    { topic: { id: 'T', name: 'Electricity', chapterName: 'c' }, prerequisites: [], practiceQuiz: null });
  assert.deepEqual(rec.links.map(l => l.kind), ['notes', 'video-search']);
  const out = applyFoundResources(rec, [
    { kind: 'video', title: 'V', creator: 'Ch', href: 'https://www.youtube.com/watch?v=abcdefghijk' },
    { kind: 'article', title: 'A', creator: 'site.org', href: 'https://site.org/a' }
  ]);
  assert.deepEqual(out.links.map(l => l.kind), ['notes', 'video', 'article']);
  assert.equal(applyFoundResources(rec, []), rec);
});
