/**
 * Import question-to-concept tags from prisma/data/question_concepts.json.
 *
 * Usage (from backend/):
 *   npx ts-node scripts/import_question_concepts.ts [path/to/question_concepts.json]
 *
 * - Validates every bankQuestionId and concept code (fails loudly if unknown).
 * - Replaces QuestionConcept rows for the tagged questions inside a transaction
 *   so it is safe to re-run.
 * - Prints per-topic coverage: questions tagged and concepts with no questions.
 */
import * as fs from 'fs';
import * as path from 'path';
import prisma from '../src/config/db';

const DEFAULT_JSON = path.resolve(__dirname, '../prisma/data/question_concepts.json');

interface QuestionTagEntry {
  concepts: string[];
  reason?: string;
}

interface QuestionConceptsFile {
  questions: Record<string, QuestionTagEntry>;
}

async function main() {
  const jsonPath = process.argv[2] || DEFAULT_JSON;
  const parsed = JSON.parse(fs.readFileSync(jsonPath, 'utf8')) as QuestionConceptsFile;
  const entries = Object.entries(parsed.questions || {});
  if (entries.length === 0) {
    throw new Error(`No question entries found in ${jsonPath}`);
  }

  const [questions, concepts] = await Promise.all([
    prisma.question.findMany({
      where: { bankQuestionId: { not: null } },
      select: { id: true, bankQuestionId: true, quiz: { select: { topicId: true } } }
    }),
    prisma.concept.findMany({
      include: { topic: { select: { id: true, name: true } } }
    })
  ]);

  const questionByBankId = new Map(questions.map(q => [q.bankQuestionId!, q]));
  const conceptByCode = new Map(concepts.map(c => [c.code, c]));

  const errors: string[] = [];
  for (const [bankId, entry] of entries) {
    if (!questionByBankId.has(bankId)) {
      errors.push(`Unknown bankQuestionId "${bankId}"`);
    }
    if (!Array.isArray(entry.concepts) || entry.concepts.length === 0) {
      errors.push(`${bankId}: must have at least one concept code`);
      continue;
    }
    for (const code of entry.concepts) {
      if (!conceptByCode.has(code)) {
        errors.push(`${bankId}: unknown concept code "${code}"`);
      }
    }
  }
  if (errors.length > 0) {
    console.error('Import aborted due to validation errors:\n  ' + errors.join('\n  '));
    process.exit(1);
  }

  const taggedQuestionIds = entries.map(([bankId]) => questionByBankId.get(bankId)!.id);
  const rowsToCreate: { questionId: string; conceptId: string; isPrimary: boolean }[] = [];
  const taggedConceptIds = new Set<string>();

  for (const [bankId, entry] of entries) {
    const q = questionByBankId.get(bankId)!;
    const seen = new Set<string>();
    entry.concepts.forEach((code, idx) => {
      if (seen.has(code)) return;
      seen.add(code);
      const concept = conceptByCode.get(code)!;
      taggedConceptIds.add(concept.id);
      rowsToCreate.push({
        questionId: q.id,
        conceptId: concept.id,
        isPrimary: idx === 0
      });
    });
  }

  await prisma.$transaction([
    prisma.questionConcept.deleteMany({ where: { questionId: { in: taggedQuestionIds } } }),
    prisma.questionConcept.createMany({ data: rowsToCreate })
  ]);

  // Coverage report per topic that has concepts
  const topicsWithConcepts = new Map<string, { name: string; conceptCodes: { code: string; id: string }[] }>();
  for (const c of concepts) {
    const existing = topicsWithConcepts.get(c.topicId) || { name: c.topic.name, conceptCodes: [] };
    existing.conceptCodes.push({ code: c.code, id: c.id });
    topicsWithConcepts.set(c.topicId, existing);
  }

  const taggedSet = new Set(taggedQuestionIds);
  console.log(`Imported ${rowsToCreate.length} question-concept tags across ${taggedQuestionIds.length} questions.\n`);
  console.log('Coverage by topic:');
  for (const [topicId, info] of topicsWithConcepts.entries()) {
    const topicQuestions = questions.filter(q => q.quiz.topicId === topicId);
    const taggedCount = topicQuestions.filter(q => taggedSet.has(q.id)).length;
    const uncoveredConcepts = info.conceptCodes
      .filter(c => !taggedConceptIds.has(c.id))
      .map(c => c.code);
    const uncoveredMsg = uncoveredConcepts.length ? uncoveredConcepts.join(', ') : 'none';
    console.log(`  - ${info.name}: ${taggedCount}/${topicQuestions.length} questions tagged | concepts with 0 questions: ${uncoveredMsg}`);
  }
}

main()
  .catch(err => {
    console.error(err);
    process.exit(1);
  })
  .finally(() => prisma.$disconnect());
