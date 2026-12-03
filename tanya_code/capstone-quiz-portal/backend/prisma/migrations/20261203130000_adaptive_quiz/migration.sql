-- RedefineTables
PRAGMA defer_foreign_keys=ON;
PRAGMA foreign_keys=OFF;
CREATE TABLE "new_Quiz" (
    "id" TEXT NOT NULL PRIMARY KEY,
    "title" TEXT NOT NULL,
    "description" TEXT,
    "topicId" TEXT NOT NULL,
    "duration" INTEGER NOT NULL,
    "isActive" BOOLEAN NOT NULL DEFAULT true,
    "shuffle" BOOLEAN NOT NULL DEFAULT false,
    "adaptive" BOOLEAN NOT NULL DEFAULT false,
    "difficulty" TEXT NOT NULL,
    "createdAt" DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
    "updatedAt" DATETIME NOT NULL,
    CONSTRAINT "Quiz_topicId_fkey" FOREIGN KEY ("topicId") REFERENCES "Topic" ("id") ON DELETE CASCADE ON UPDATE CASCADE
);
INSERT INTO "new_Quiz" ("createdAt", "description", "difficulty", "duration", "id", "isActive", "shuffle", "title", "topicId", "updatedAt") SELECT "createdAt", "description", "difficulty", "duration", "id", "isActive", "shuffle", "title", "topicId", "updatedAt" FROM "Quiz";
DROP TABLE "Quiz";
ALTER TABLE "new_Quiz" RENAME TO "Quiz";
CREATE TABLE "new_QuizAttempt" (
    "id" TEXT NOT NULL PRIMARY KEY,
    "userId" TEXT NOT NULL,
    "quizId" TEXT NOT NULL,
    "startedAt" DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
    "submittedAt" DATETIME,
    "timeSpent" INTEGER,
    "score" REAL,
    "status" TEXT NOT NULL DEFAULT 'IN_PROGRESS',
    "evaluationJson" TEXT,
    "adaptive" BOOLEAN NOT NULL DEFAULT false,
    "thetaTrace" TEXT,
    "createdAt" DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
    "updatedAt" DATETIME NOT NULL,
    CONSTRAINT "QuizAttempt_userId_fkey" FOREIGN KEY ("userId") REFERENCES "User" ("id") ON DELETE CASCADE ON UPDATE CASCADE,
    CONSTRAINT "QuizAttempt_quizId_fkey" FOREIGN KEY ("quizId") REFERENCES "Quiz" ("id") ON DELETE CASCADE ON UPDATE CASCADE
);
INSERT INTO "new_QuizAttempt" ("createdAt", "evaluationJson", "id", "quizId", "score", "startedAt", "status", "submittedAt", "timeSpent", "updatedAt", "userId") SELECT "createdAt", "evaluationJson", "id", "quizId", "score", "startedAt", "status", "submittedAt", "timeSpent", "updatedAt", "userId" FROM "QuizAttempt";
DROP TABLE "QuizAttempt";
ALTER TABLE "new_QuizAttempt" RENAME TO "QuizAttempt";
PRAGMA foreign_keys=ON;
PRAGMA defer_foreign_keys=OFF;


-- Data: quizzes whose questions all carry IRT parameters run as adaptive tests.
UPDATE "Quiz" SET "adaptive" = true
WHERE EXISTS (SELECT 1 FROM "Question" q WHERE q."quizId" = "Quiz"."id")
  AND NOT EXISTS (
    SELECT 1 FROM "Question" q
    WHERE q."quizId" = "Quiz"."id" AND (q."irtA" IS NULL OR q."irtB" IS NULL)
  );
