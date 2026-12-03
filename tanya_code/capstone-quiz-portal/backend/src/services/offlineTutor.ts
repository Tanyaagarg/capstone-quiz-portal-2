import prisma from '../config/db';
import type { GroundedExplanationPayload, TutorAnswer } from './adaptiveService';

/**
 * Tutor answers built from the study material in the database, used when the
 * Python ML/RAG engine is unreachable (e.g. on the free Vercel deployment).
 * It finds the most relevant topic and quotes the sentences that best match the
 * question, so students still get a useful, curriculum-grounded reply.
 */

const STOPWORDS = new Set(
  ('a an the is are was were be been being of in on at to for from by with and or not no what which who whom ' +
    'why how when where does do did can could should would will shall may might must this that these those it its ' +
    'i me my we our you your he she they them their there here than then so if as about into over under explain ' +
    'tell please define meaning mean means give example examples difference between more directly still stuck again ' +
    'help understand know want need get got some any also just very much many')
    .split(' ')
);

const tokens = (s: string) =>
  (s.toLowerCase().match(/[a-z0-9]+/g) || [])
    .filter((w) => w.length > 2 && !STOPWORDS.has(w))
    .map((w) => w.replace(/(ies|es|s)$/, (m) => (m === 'ies' ? 'y' : '')));

const sentences = (s: string) =>
  (s || '')
    .replace(/\s+/g, ' ')
    .split(/(?<=[.!?])\s+(?=[A-Z0-9(])/)
    .map((x) => x.trim())
    .filter((x) => x.length > 25);

function overlap(words: string[], text: string): number {
  if (!words.length) return 0;
  const set = new Set(tokens(text));
  return words.reduce((n, w) => n + (set.has(w) ? 1 : 0), 0);
}

type TopicWithContent = {
  id: string;
  name: string;
  chapter: { name: string } | null;
  content: { learnText: string; notes: string; examples: string; formula: string } | null;
};

async function findTopic(payload: GroundedExplanationPayload, words: string[]): Promise<TopicWithContent | null> {
  const include = { chapter: { select: { name: true } }, content: true } as const;
  if (payload.topicId) {
    const t = await prisma.topic.findUnique({ where: { id: payload.topicId }, include });
    if (t?.content) return t;
  }
  if (!words.length) return null;

  const all = await prisma.topic.findMany({ include });
  let best: TopicWithContent | null = null;
  let bestScore = 0;
  for (const t of all) {
    if (!t.content) continue;
    // Topic and chapter names count extra: they say what the topic is about
    const score =
      3 * overlap(words, t.name) +
      overlap(words, t.chapter?.name || '') +
      overlap(words, `${t.content.learnText} ${t.content.notes} ${t.content.formula}`);
    if (score > bestScore) {
      bestScore = score;
      best = t;
    }
  }
  return bestScore >= 1 ? best : null;
}

function bestSentences(words: string[], text: string, n: number): string[] {
  const list = sentences(text);
  if (!words.length) return list.slice(0, n);
  const ranked = list
    .map((s, i) => ({ s, i, score: overlap(words, s) }))
    .filter((x) => x.score > 0)
    .sort((a, b) => b.score - a.score || a.i - b.i)
    .slice(0, n)
    .sort((a, b) => a.i - b.i); // keep the original reading order
  return ranked.length ? ranked.map((x) => x.s) : list.slice(0, n);
}

export async function offlineTutorAnswer(payload: GroundedExplanationPayload): Promise<TutorAnswer> {
  const query = payload.userQuery || '';
  const isHint = payload.mode === 'hint';
  // For hints, the question itself says what concept is needed; never use the answer
  let words = tokens(isHint ? `${payload.questionText || ''} ${query}` : query);
  // Follow-ups like "explain more directly" carry no keywords: reuse the last real question
  if (!words.length && payload.history?.length) {
    const prev = [...payload.history].reverse().find((t) => t.role === 'user' && tokens(t.content).length);
    if (prev) words = tokens(prev.content);
  }
  const topic = await findTopic(payload, words);

  if (!topic || !topic.content) {
    const names = (await prisma.topic.findMany({ select: { name: true }, take: 6 })).map((t) => t.name);
    return {
      text:
        "I couldn't find that in the Class 10 study material. Try asking about a specific concept, for example " +
        names.slice(0, 3).map((n) => `*${n}*`).join(', ') +
        '.',
      sources: [],
      usedLlm: false
    };
  }

  const c = topic.content;
  const where = `${topic.chapter?.name ? topic.chapter.name + ' › ' : ''}${topic.name}`;
  const formula = c.formula && c.formula !== 'N/A' ? c.formula.trim() : '';
  const source = {
    ref: 'NCERT',
    title: where,
    excerpt: sentences(c.learnText)[0]?.slice(0, 200) || ''
  };

  if (isHint) {
    const level = Math.max(1, Math.min(3, payload.hintLevel || 1));
    const lines = bestSentences(words, `${c.learnText} ${c.notes}`, level);
    let text = `**Hint ${level}** — think about *${topic.name}*.\n\n${lines.map((l) => `> ${l}`).join('\n>\n')}`;
    if (level >= 2 && formula) text += `\n\n**Useful formula:** ${formula}`;
    text += '\n\nUse this idea to rule out the options that contradict it.';
    return { text, sources: [source], usedLlm: false };
  }

  const explain = bestSentences(words, c.learnText, 3);
  const notes = bestSentences(words, c.notes, 2).filter((s) => !explain.includes(s));
  const example = sentences(c.examples)[0];

  let text = `**${topic.name}**\n\n${explain.join(' ')}`;
  if (notes.length) text += `\n\n**Key points**\n${notes.map((n) => `- ${n}`).join('\n')}`;
  if (formula) text += `\n\n**Formula:** ${formula}`;
  if (example) text += `\n\n**Example:** ${example}`;
  text += `\n\n_From the study notes for ${where}. Open that module for the full explanation._`;

  return { text, sources: [source], usedLlm: false };
}
