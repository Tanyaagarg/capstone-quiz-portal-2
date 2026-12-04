/**
 * Replace the curriculum with content from two CSV files.
 *
 * Usage (from backend/):
 *   npx ts-node scripts/import_csv_content.ts <learning_material.csv> <calibrated_questions.csv>
 *
 * learning_material.csv  columns: chapter, topic, learn_text, notes, examples, formula
 * calibrated_questions.csv columns: question_id, chapter, topic, bloom_level, difficulty,
 *   question_text, option_a..option_d, correct_answer, irt_a, irt_b, irt_c, explanation
 *
 * WARNING: deletes ALL existing chapters, topics, study content, quizzes, questions and
 * quiz attempts (cascade) before importing. Back up prisma/dev.db first.
 */
import { PrismaClient } from '@prisma/client';
import * as XLSX from 'xlsx';
import * as fs from 'fs';

const prisma = new PrismaClient();

type Row = Record<string, string>;

function readCsv(path: string): Row[] {
  const wb = XLSX.read(fs.readFileSync(path, 'utf8'), { type: 'string', raw: true });
  const sheet = wb.Sheets[wb.SheetNames[0]];
  return XLSX.utils.sheet_to_json<Row>(sheet, { defval: '', raw: false }).map((r) => {
    const out: Row = {};
    for (const [k, v] of Object.entries(r)) out[k.trim()] = String(v ?? '').trim();
    return out;
  });
}

const key = (chapter: string, topic: string) => `${chapter}\u0000${topic}`;
const LEVEL: Record<string, number> = { EASY: 0, MEDIUM: 1, HARD: 2 };

async function main() {
  const [materialPath, questionsPath] = process.argv.slice(2);
  if (!materialPath || !questionsPath) {
    console.error('Usage: ts-node scripts/import_csv_content.ts <learning_material.csv> <calibrated_questions.csv>');
    process.exit(1);
  }

  const material = readCsv(materialPath);
  const questions = readCsv(questionsPath);

  // ── Validate before touching the database ─────────────────────────
  const errors: string[] = [];
  const topicOrder: Array<{ chapter: string; topic: string }> = [];
  const seen = new Set<string>();
  for (const [i, m] of material.entries()) {
    if (!m.chapter || !m.topic) errors.push(`material row ${i + 2}: missing chapter/topic`);
    const k = key(m.chapter, m.topic);
    if (seen.has(k)) errors.push(`material row ${i + 2}: duplicate topic "${m.topic}"`);
    seen.add(k);
    topicOrder.push({ chapter: m.chapter, topic: m.topic });
  }
  for (const [i, q] of questions.entries()) {
    const where = `question ${q.question_id || `row ${i + 2}`}`;
    if (!seen.has(key(q.chapter, q.topic))) errors.push(`${where}: topic "${q.topic}" not in learning material`);
    if (!['A', 'B', 'C', 'D'].includes(q.correct_answer)) errors.push(`${where}: bad correct_answer "${q.correct_answer}"`);
    if (!(q.difficulty in LEVEL)) errors.push(`${where}: bad difficulty "${q.difficulty}"`);
    if (!q.question_text || !q.option_a || !q.option_b || !q.option_c || !q.option_d) errors.push(`${where}: empty text/option`);
  }
  if (errors.length) {
    console.error(`Validation failed (${errors.length} problems):\n  ` + errors.slice(0, 30).join('\n  '));
    process.exit(1);
  }

  // ── Wipe old curriculum (cascades to quizzes, questions, attempts) ─
  const removed = await prisma.chapter.deleteMany({});
  // Topic ids stored on users are now stale
  await prisma.user.updateMany({ data: { learnedTopics: '[]' } });
  console.log(`Removed ${removed.count} old chapters (and their topics, quizzes, questions, attempts).`);

  // ── Import ────────────────────────────────────────────────────────
  const chapterIds = new Map<string, string>();
  const topicIds = new Map<string, string>();
  const prevTopicInChapter = new Map<string, string>();

  for (const m of material) {
    let chapterId = chapterIds.get(m.chapter);
    if (!chapterId) {
      // Cognitive diagnostics (e.g. "Fluid Intelligence (Gf)") are not curriculum.
      const kind = /fluid intelligence|\(gf\)/i.test(m.chapter) ? 'DIAGNOSTIC' : 'CURRICULUM';
      chapterId = (await prisma.chapter.create({ data: { name: m.chapter, kind } })).id;
      chapterIds.set(m.chapter, chapterId);
    }

    const topic = await prisma.topic.create({
      data: {
        name: m.topic,
        chapterId,
        content: {
          create: {
            learnText: m.learn_text,
            notes: m.notes,
            examples: m.examples,
            formula: m.formula && m.formula !== 'N/A' ? m.formula : '',
          },
        },
      },
    });
    topicIds.set(key(m.chapter, m.topic), topic.id);

    // Topics in a chapter build on each other in the order given
    const prev = prevTopicInChapter.get(m.chapter);
    if (prev) await prisma.topicPrerequisite.create({ data: { topicId: topic.id, prerequisiteId: prev } });
    prevTopicInChapter.set(m.chapter, topic.id);
  }

  // One quiz per topic, questions ordered easy → hard as in the CSV
  let questionCount = 0;
  for (const { chapter, topic } of topicOrder) {
    const qs = questions.filter((q) => q.chapter === chapter && q.topic === topic);
    if (qs.length === 0) continue;

    // Quiz difficulty = rounded average question difficulty
    const avg = qs.reduce((s, q) => s + LEVEL[q.difficulty], 0) / qs.length;
    const difficulty = (['EASY', 'MEDIUM', 'HARD'] as const)[Math.round(avg)];

    await prisma.quiz.create({
      data: {
        title: `${topic} Quiz`,
        description: `${qs.length} calibrated questions on ${topic} (${chapter}).`,
        topicId: topicIds.get(key(chapter, topic))!,
        duration: qs.length * 60, // one minute per question
        difficulty,
        isActive: true,
        shuffle: false,
        questions: {
          create: qs.map((q) => ({
            text: q.question_text,
            optionA: q.option_a,
            optionB: q.option_b,
            optionC: q.option_c,
            optionD: q.option_d,
            correctAnswer: q.correct_answer,
            difficulty: q.difficulty,
          })),
        },
      },
    });
    questionCount += qs.length;
  }

  console.log(
    `Imported ${chapterIds.size} chapters, ${topicIds.size} topics with study content, ` +
      `${topicOrder.length} quizzes, ${questionCount} questions.`
  );
}

main()
  .catch((e) => {
    console.error(e);
    process.exit(1);
  })
  .finally(() => prisma.$disconnect());
