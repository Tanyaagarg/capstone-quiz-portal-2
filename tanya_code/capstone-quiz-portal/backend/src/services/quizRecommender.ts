/**
 * Next-quiz selection from IRT information plus BKT mastery.
 *
 *   score = need × fit × (ACTIVE_PATH_WEIGHT if the topic unblocks work in progress)
 *
 *   need — how much the student still has to learn on the topic:
 *          1 − BKT P(known) when the topic has been assessed; otherwise the IRT
 *          prior, 1 − expected proportion correct on the quiz at the student's θ
 *          (the same idea the BKT engine uses to seed P(L0)).
 *   fit  — how well the quiz's items can measure and stretch this student: the
 *          mean Fisher information at θ of the items the quiz would use
 *          (the best `cat_items` for an adaptive quiz, all items otherwise),
 *          scaled so the best candidate has fit 1.
 *   active path — the topic is a prerequisite gap of a topic the student has
 *          already attempted but not mastered, so fixing it unblocks work in
 *          progress; without this, never-assessed topics (whose IRT-prior need
 *          is high for a low-θ student) would crowd out known gaps.
 *
 * Only topics that are not mastered and whose prerequisites are in place are
 * candidates (readiness comes from the multi-hop learning-path walk), so the
 * ranking never sends a student past a gap. Within an adaptive quiz the CAT
 * then picks each question by maximum information at the running θ.
 *
 * Pure functions (no database) so they can be unit-tested.
 */

export interface ItemIrt { a: number; b: number; c: number }

export interface CandidateQuiz {
  quizId: string;
  topicId: string;
  adaptive: boolean;
  items: ItemIrt[]; // items with IRT parameters
}

export interface TopicState {
  pKnown: number | null; // BKT (or score fallback) 0–1; null = never assessed
  mastered: boolean;
  ready: boolean; // no prerequisite gaps upstream
  unblocks?: string[]; // attempted, unmastered topics this topic is a gap for
}

export interface RankedQuiz {
  quizId: string;
  topicId: string;
  score: number;
  need: number;
  needSource: 'bkt' | 'irt_prior';
  fit: number;
  unblocks: string[];
  meanInformation: number;
  expectedCorrectPercent: number; // IRT expected % correct at θ over the quiz items
}

/** Number of items an adaptive quiz asks at minimum (CAT min_items). */
export const CAT_ITEMS = 6;

/** Priority for a topic that unblocks topics the student is already working on. */
export const ACTIVE_PATH_WEIGHT = 1.5;

export function p3pl(theta: number, it: ItemIrt): number {
  return it.c + (1 - it.c) / (1 + Math.exp(-it.a * (theta - it.b)));
}

/** 3PL Fisher information at θ. */
export function itemInformation(theta: number, it: ItemIrt): number {
  const p = p3pl(theta, it);
  if (p <= 0 || p >= 1) return 0;
  return (it.a ** 2) * ((p - it.c) ** 2 / (1 - it.c) ** 2) * ((1 - p) / p);
}

function meanInformation(theta: number, q: CandidateQuiz, catItems: number): number {
  const infos = q.items.map(it => itemInformation(theta, it)).sort((x, y) => y - x);
  const used = q.adaptive ? infos.slice(0, Math.min(catItems, infos.length)) : infos;
  return used.length ? used.reduce((s, x) => s + x, 0) / used.length : 0;
}

export function rankQuizzes(
  theta: number,
  candidates: CandidateQuiz[],
  topics: Map<string, TopicState>,
  catItems = CAT_ITEMS
): RankedQuiz[] {
  const eligible = candidates.filter(q => {
    const t = topics.get(q.topicId);
    return q.items.length > 0 && (!t || (t.ready && !t.mastered));
  });

  const rows = eligible.map(q => {
    const info = meanInformation(theta, q, catItems);
    const expected = q.items.reduce((s, it) => s + p3pl(theta, it), 0) / q.items.length;
    const pKnown = topics.get(q.topicId)?.pKnown ?? null;
    const need = pKnown !== null ? 1 - pKnown : 1 - expected;
    return { q, info, expected, need, needSource: (pKnown !== null ? 'bkt' : 'irt_prior') as RankedQuiz['needSource'] };
  });

  const maxInfo = Math.max(0, ...rows.map(r => r.info));
  return rows
    .map(r => {
      const fit = maxInfo > 0 ? r.info / maxInfo : 0;
      const unblocks = topics.get(r.q.topicId)?.unblocks ?? [];
      const weight = unblocks.length > 0 ? ACTIVE_PATH_WEIGHT : 1;
      return {
        quizId: r.q.quizId,
        topicId: r.q.topicId,
        score: +(r.need * fit * weight).toFixed(4),
        need: +r.need.toFixed(4),
        needSource: r.needSource,
        fit: +fit.toFixed(4),
        unblocks,
        meanInformation: +r.info.toFixed(4),
        expectedCorrectPercent: Math.round(r.expected * 100)
      };
    })
    .sort((x, y) => y.score - x.score || y.need - x.need);
}
