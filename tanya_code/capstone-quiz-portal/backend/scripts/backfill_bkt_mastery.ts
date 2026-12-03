/**
 * Replay every completed quiz attempt through the BKT engine, oldest first,
 * to fill TopicMastery / TopicMasteryEvent for attempts made before BKT was
 * wired into the portal.
 *
 * Usage (from backend/, with the Python engine running):
 *   npx ts-node scripts/backfill_bkt_mastery.ts
 *
 * Safe to re-run: attempts that already have a mastery event are skipped.
 * Theta before each attempt comes from its stored evaluationJson.thetaBefore
 * (0 if missing).
 */
import prisma from '../src/config/db';
import { updateBktMastery, updateConceptBktMastery } from '../src/services/bktMasteryService';

async function main() {
  const attempts = await prisma.quizAttempt.findMany({
    where: { status: 'COMPLETED' },
    orderBy: [{ submittedAt: 'asc' }, { createdAt: 'asc' }],
    include: {
      quiz: { select: { topicId: true } },
      responses: { orderBy: { createdAt: 'asc' }, include: { question: true } },
      masteryEvents: { select: { id: true } },
      conceptMasteryEvents: { select: { id: true } }
    }
  });

  let updated = 0;
  let conceptUpdated = 0;
  let skipped = 0;
  for (const att of attempts) {
    const hasTopic = att.masteryEvents.length > 0;
    const hasConcept = att.conceptMasteryEvents.length > 0;
    if (hasTopic && hasConcept) { skipped++; continue; }

    let thetaBefore = 0;
    try { thetaBefore = JSON.parse(att.evaluationJson || '{}').thetaBefore ?? 0; } catch { /* keep 0 */ }

    const answers = att.responses
      .filter(r => r.selectedAnswer)
      .map(r => ({
        questionId: r.questionId,
        isCorrect: r.selectedAnswer === r.question.correctAnswer,
        irtA: r.question.irtA,
        irtB: r.question.irtB,
        irtC: r.question.irtC,
        timeSpent: r.timeSpent
      }));

    if (answers.length === 0) { skipped++; continue; }

    const payload = {
      userId: att.userId,
      topicId: att.quiz.topicId,
      quizAttemptId: att.id,
      thetaBefore,
      answers
    };

    if (!hasTopic) {
      const res = await updateBktMastery(payload);
      if (res) {
        updated++;
        console.log(`${att.id}  ${res.pKnownBefore.toFixed(3)} → ${res.pKnown.toFixed(3)}  ${res.status}`);
      } else {
        skipped++;
      }
    } else {
      const n = await updateConceptBktMastery(payload);
      if (n > 0) {
        conceptUpdated++;
        console.log(`${att.id}  backfilled ${n} concept(s)`);
      } else {
        skipped++;
      }
    }
  }
  console.log(`Done: ${updated} full attempts + ${conceptUpdated} concept-only attempts applied, ${skipped} skipped.`);
}

main()
  .catch(err => { console.error(err); process.exit(1); })
  .finally(() => prisma.$disconnect());
