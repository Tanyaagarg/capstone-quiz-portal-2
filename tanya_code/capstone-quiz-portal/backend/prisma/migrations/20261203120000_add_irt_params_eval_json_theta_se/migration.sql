-- AlterTable
ALTER TABLE "Question" ADD COLUMN "bankQuestionId" TEXT;
ALTER TABLE "Question" ADD COLUMN "explanation" TEXT;
ALTER TABLE "Question" ADD COLUMN "irtA" REAL;
ALTER TABLE "Question" ADD COLUMN "irtB" REAL;
ALTER TABLE "Question" ADD COLUMN "irtC" REAL;

-- AlterTable
ALTER TABLE "QuizAttempt" ADD COLUMN "evaluationJson" TEXT;

-- RedefineTables
PRAGMA defer_foreign_keys=ON;
PRAGMA foreign_keys=OFF;
CREATE TABLE "new_User" (
    "id" TEXT NOT NULL PRIMARY KEY,
    "username" TEXT NOT NULL,
    "email" TEXT NOT NULL,
    "password" TEXT NOT NULL,
    "role" TEXT NOT NULL,
    "learningStyle" TEXT NOT NULL DEFAULT 'Visual Learner',
    "readingSpeed" TEXT NOT NULL DEFAULT 'Average',
    "workingMemory" TEXT NOT NULL DEFAULT 'Average',
    "processingSpeed" TEXT NOT NULL DEFAULT 'Average',
    "theta" REAL NOT NULL DEFAULT 0.0,
    "thetaSe" REAL NOT NULL DEFAULT 1.0,
    "learnedTopics" TEXT NOT NULL DEFAULT '[]',
    "xp" INTEGER NOT NULL DEFAULT 0,
    "iqScore" REAL NOT NULL DEFAULT 100.0,
    "createdAt" DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
    "updatedAt" DATETIME NOT NULL
);
INSERT INTO "new_User" ("createdAt", "email", "id", "iqScore", "learnedTopics", "learningStyle", "password", "processingSpeed", "readingSpeed", "role", "theta", "updatedAt", "username", "workingMemory", "xp") SELECT "createdAt", "email", "id", "iqScore", "learnedTopics", "learningStyle", "password", "processingSpeed", "readingSpeed", "role", "theta", "updatedAt", "username", "workingMemory", "xp" FROM "User";
DROP TABLE "User";
ALTER TABLE "new_User" RENAME TO "User";
CREATE UNIQUE INDEX "User_username_key" ON "User"("username");
CREATE UNIQUE INDEX "User_email_key" ON "User"("email");
PRAGMA foreign_keys=ON;
PRAGMA defer_foreign_keys=OFF;

