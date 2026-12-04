import { Response } from 'express';
import prisma from '../config/db';
import { AdaptiveService } from '../services/adaptiveService';
import { saveQuizProgress, getQuizProgress } from '../config/redis';
import { submitQuizAttempt } from '../services/quizService';
import { currentAdaptiveState, answerAdaptiveQuestion, AdaptiveQuizError } from '../services/adaptiveQuizService';
import { AuthRequest } from '../middleware/auth';
import path from 'path';
import {
  getTopicContext,
  getStudentTopicMastery,
  getPrerequisiteStatuses,
  topicIdsToNames,
  getTopicAttemptHistory,
  attemptTime,
  optionsOf
} from '../services/tutorContextService';
import { buildAttemptRecommendations } from '../services/studyRecommendationService';

// Teacher: Create a Quiz
export const createQuiz = async (req: AuthRequest, res: Response) => {
  try {
    const { title, description, topicId, duration, isActive, shuffle, difficulty } = req.body;

    if (!title || !topicId || !duration || !difficulty) {
      return res.status(400).json({ error: 'Title, topicId, duration, and difficulty are required.' });
    }

    const quiz = await prisma.quiz.create({
      data: {
        title: title.trim(),
        description: description?.trim() || null,
        topicId,
        duration: parseInt(duration), // in seconds
        isActive: isActive !== undefined ? Boolean(isActive) : true,
        shuffle: shuffle !== undefined ? Boolean(shuffle) : false,
        difficulty: difficulty as string
      }
    });

    return res.status(201).json(quiz);
  } catch (error) {
    console.error('Create quiz error:', error);
    return res.status(500).json({ error: 'Failed to create quiz.' });
  }
};

// Teacher: Get all quizzes with stats
export const getQuizzes = async (req: AuthRequest, res: Response) => {
  try {
    const quizzes = await prisma.quiz.findMany({
      include: {
        topic: {
          include: { chapter: true }
        },
        _count: {
          select: { questions: true, attempts: true }
        }
      },
      orderBy: { createdAt: 'desc' }
    });
    return res.json(quizzes);
  } catch (error) {
    console.error('Get quizzes error:', error);
    return res.status(500).json({ error: 'Failed to fetch quizzes.' });
  }
};

// Student & Teacher: Get Quiz detail (strips answers if Student)
export const getQuizById = async (req: AuthRequest, res: Response) => {
  try {
    const { id } = req.params;
    const isTeacher = req.user?.role === 'TEACHER';

    const quiz = await prisma.quiz.findUnique({
      where: { id },
      include: {
        questions: true,
        topic: {
          include: { chapter: true }
        }
      }
    });

    if (!quiz) {
      return res.status(404).json({ error: 'Quiz not found' });
    }

    // Adaptive quiz: students get questions one at a time from the attempt,
    // never the whole pool.
    if (!isTeacher && quiz.adaptive) {
      return res.json({ ...quiz, questionCount: quiz.questions.length, questions: [] });
    }

    // Security: If user is student, we strip the correct answers from questions list
    if (!isTeacher) {
      quiz.questions = quiz.questions.map((q) => {
        const { correctAnswer, ...rest } = q;
        return rest as any;
      });

      // Handle shuffling if requested
      if (quiz.shuffle) {
        quiz.questions.sort(() => Math.random() - 0.5);
      }
    }

    return res.json(quiz);
  } catch (error) {
    console.error('Get quiz by id error:', error);
    return res.status(500).json({ error: 'Failed to retrieve quiz details.' });
  }
};

// Teacher: Add manual question
export const addQuestion = async (req: AuthRequest, res: Response) => {
  try {
    const { quizId } = req.params;
    const { text, optionA, optionB, optionC, optionD, correctAnswer, difficulty } = req.body;

    if (!text || !optionA || !optionB || !optionC || !optionD || !correctAnswer || !difficulty) {
      return res.status(400).json({ error: 'All question fields are required.' });
    }

    const question = await prisma.question.create({
      data: {
        quizId,
        text: text.trim(),
        optionA: optionA.trim(),
        optionB: optionB.trim(),
        optionC: optionC.trim(),
        optionD: optionD.trim(),
        correctAnswer: correctAnswer as string,
        difficulty: difficulty as string
      }
    });

    return res.status(201).json(question);
  } catch (error) {
    console.error('Add question error:', error);
    return res.status(500).json({ error: 'Failed to add question.' });
  }
};

// Teacher: Upload image for a question
export const uploadQuestionImage = async (req: AuthRequest, res: Response) => {
  try {
    const { questionId } = req.params;
    if (!req.file) {
      return res.status(400).json({ error: 'No image file provided.' });
    }

    const imageUrl = `/uploads/${req.file.filename}`;

    const question = await prisma.question.update({
      where: { id: questionId },
      data: { imageUrl }
    });

    return res.json({ message: 'Image uploaded successfully', question });
  } catch (error) {
    console.error('Upload image error:', error);
    return res.status(500).json({ error: 'Failed to upload question image.' });
  }
};

// Teacher: Smart Image Uploader (Links image file with placeholder Excel references)
export const smartUploadImage = async (req: AuthRequest, res: Response) => {
  try {
    if (!req.file) {
      return res.status(400).json({ error: 'No image file provided.' });
    }

    const originalName = req.file.originalname; // e.g. "triangle.png"
    const relativeUrl = `/uploads/${req.file.filename}`;

    // Find and update all questions that have this originalName as their imageUrl placeholder
    const updateResult = await prisma.question.updateMany({
      where: {
        imageUrl: originalName
      },
      data: {
        imageUrl: relativeUrl
      }
    });

    return res.json({
      message: `Image processed. Linked to ${updateResult.count} Excel-imported placeholder question(s).`,
      imageUrl: relativeUrl,
      linkedCount: updateResult.count
    });
  } catch (error) {
    console.error('Smart upload error:', error);
    return res.status(500).json({ error: 'Failed to process smart image upload.' });
  }
};

// Student: Start quiz attempt
export const startQuizAttempt = async (req: AuthRequest, res: Response) => {
  try {
    // Accept quizId from route params (/quizzes/:quizId/start) OR body (/attempts/start)
    const quizId = req.params.quizId || req.body.quizId;
    const userId = req.user?.id;

    if (!userId || !quizId) {
      return res.status(400).json({ error: 'QuizId is required.' });
    }

    // Verify quiz exists and is active
    const quiz = await prisma.quiz.findUnique({
      where: { id: quizId }
    });

    if (!quiz || !quiz.isActive) {
      return res.status(400).json({ error: 'Quiz is not available or inactive.' });
    }

    // Check if there is an existing incomplete attempt. If so, return it so they can resume!
    const existingAttempt = await prisma.quizAttempt.findFirst({
      where: {
        userId,
        quizId,
        status: 'IN_PROGRESS'
      },
      include: {
        quiz: {
          include: {
            questions: true
          }
        }
      }
    });

    if (existingAttempt?.adaptive) {
      const { questions, ...quizInfo } = existingAttempt.quiz;
      return res.json({
        message: 'Resumed existing adaptive quiz attempt',
        attempt: { ...existingAttempt, quiz: { ...quizInfo, questions: [] } },
        adaptiveState: await currentAdaptiveState(existingAttempt.id)
      });
    }

    if (existingAttempt) {
      // Fetch progress from Redis to restore state
      const cachedProgress = await getQuizProgress(existingAttempt.id);

      // Security strip correct answers from questions
      existingAttempt.quiz.questions = existingAttempt.quiz.questions.map((q) => {
        const { correctAnswer, ...rest } = q;
        return rest as any;
      });

      return res.json({
        message: 'Resumed existing quiz attempt',
        attempt: existingAttempt,
        cachedProgress: cachedProgress || { responses: {} }
      });
    }

    // Create a new attempt
    const newAttempt = await prisma.quizAttempt.create({
      data: {
        userId,
        quizId,
        status: 'IN_PROGRESS',
        adaptive: quiz.adaptive
      },
      include: {
        quiz: {
          include: {
            questions: true
          }
        }
      }
    });

    if (newAttempt.adaptive) {
      const { questions, ...quizInfo } = newAttempt.quiz;
      return res.status(201).json({
        message: 'New adaptive quiz attempt started',
        attempt: { ...newAttempt, quiz: { ...quizInfo, questions: [] } },
        adaptiveState: await currentAdaptiveState(newAttempt.id)
      });
    }

    // Save empty cache state in Redis
    const initialProgress = { responses: {} };
    await saveQuizProgress(newAttempt.id, initialProgress);

    // Strip correct answers from response
    newAttempt.quiz.questions = newAttempt.quiz.questions.map((q) => {
      const { correctAnswer, ...rest } = q;
      return rest as any;
    });

    return res.status(201).json({
      message: 'New quiz attempt started',
      attempt: newAttempt,
      cachedProgress: initialProgress
    });
  } catch (error) {
    console.error('Start quiz error:', error);
    return res.status(500).json({ error: 'Failed to start quiz attempt.' });
  }
};

// Student: Auto-save quiz progress (called every 5 seconds)
export const autoSaveAttempt = async (req: AuthRequest, res: Response) => {
  try {
    const { attemptId } = req.params;
    const { responses } = req.body; // format: { [questionId]: { selectedAnswer, timeSpent, answerChanges } }

    if (!responses) {
      return res.status(400).json({ error: 'Progress data (responses) is required.' });
    }

    // Verify attempt belongs to user and is active
    const attempt = await prisma.quizAttempt.findUnique({
      where: { id: attemptId }
    });

    if (!attempt || attempt.userId !== req.user?.id || attempt.status !== 'IN_PROGRESS') {
      return res.status(400).json({ error: 'Invalid or closed quiz attempt.' });
    }

    // Save to Redis
    await saveQuizProgress(attemptId, { responses });

    return res.json({ message: 'Progress saved successfully.' });
  } catch (error) {
    console.error('Auto-save progress error:', error);
    return res.status(500).json({ error: 'Failed to auto-save quiz progress.' });
  }
};

// Student: answer the current question of an adaptive quiz → next question (or done)
export const answerAdaptive = async (req: AuthRequest, res: Response) => {
  try {
    const userId = req.user?.id;
    if (!userId) return res.status(401).json({ error: 'Unauthorized' });
    const state = await answerAdaptiveQuestion(req.params.attemptId, userId, req.body || {});
    return res.json(state);
  } catch (error: any) {
    if (error instanceof AdaptiveQuizError) {
      if (error.status === 409) {
        // Stale/double submit: return the current question so the client can resync.
        const state = await currentAdaptiveState(req.params.attemptId).catch(() => null);
        return res.status(409).json({ error: error.message, state });
      }
      return res.status(error.status).json({ error: error.message });
    }
    console.error('Adaptive answer error:', error);
    return res.status(500).json({ error: 'Failed to record answer.' });
  }
};

// Student: Submit quiz attempt
export const submitQuiz = async (req: AuthRequest, res: Response) => {
  try {
    const { attemptId } = req.params;
    const { responses } = req.body; // Optional final selections

    // Verify attempt status
    const attempt = await prisma.quizAttempt.findUnique({
      where: { id: attemptId }
    });

    if (!attempt || attempt.userId !== req.user?.id) {
      return res.status(404).json({ error: 'Quiz attempt not found.' });
    }

    if (attempt.status === 'COMPLETED') {
      return res.status(400).json({ error: 'This quiz has already been submitted.' });
    }

    // Evaluate attempt
    const completedAttempt = await submitQuizAttempt(attemptId, responses);

    return res.json({
      message: 'Quiz submitted successfully',
      attempt: completedAttempt,
      adaptiveUpdate: (completedAttempt as any).adaptiveUpdate || null
    });
  } catch (error: any) {
    console.error('Submit quiz error:', error);
    return res.status(500).json({ error: error.message || 'Failed to submit quiz attempt.' });
  }
};

// Teacher: Toggle quiz active/inactive status
export const toggleQuizStatus = async (req: AuthRequest, res: Response) => {
  try {
    const { id } = req.params;
    // isActive is optional: without it the quiz's current status is flipped
    const { isActive } = req.body || {};

    const current = await prisma.quiz.findUnique({ where: { id }, select: { isActive: true } });
    if (!current) {
      return res.status(404).json({ error: 'Quiz not found.' });
    }

    const quiz = await prisma.quiz.update({
      where: { id },
      data: { isActive: isActive === undefined ? !current.isActive : Boolean(isActive) }
    });

    return res.json({ message: `Quiz status updated to ${quiz.isActive ? 'Active' : 'Inactive'}`, quiz });
  } catch (error) {
    console.error('Toggle quiz status error:', error);
    return res.status(500).json({ error: 'Failed to toggle quiz status.' });
  }
};

// Student & Teacher: Get finished attempt results
export const getAttemptResults = async (req: AuthRequest, res: Response) => {
  try {
    const { attemptId } = req.params;
    const userId = req.user?.id;
    const isTeacher = req.user?.role === 'TEACHER';

    const attempt = await prisma.quizAttempt.findUnique({
      where: { id: attemptId },
      include: {
        quiz: {
          include: {
            questions: true,
            topic: { include: { chapter: true } }
          }
        },
        responses: {
          include: { question: true },
          orderBy: { createdAt: 'asc' } // adaptive: the order questions were served
        }
      }
    });

    if (!attempt) {
      return res.status(404).json({ error: 'Quiz attempt not found.' });
    }

    // Security: Student can only view their own attempts
    if (!isTeacher && attempt.userId !== userId) {
      return res.status(403).json({ error: 'Access denied. You cannot view this attempt.' });
    }

    // Responses are saved in parallel, so list them in the order the quiz showed the questions
    const position = new Map(attempt.quiz.questions.map((q, i) => [q.id, i]));
    attempt.responses.sort(
      (a, b) => (position.get(a.questionId) ?? Infinity) - (position.get(b.questionId) ?? Infinity)
    );

    return res.json(attempt);
  } catch (error) {
    console.error('Get attempt results error:', error);
    return res.status(500).json({ error: 'Failed to retrieve attempt results.' });
  }
};


export const getAttemptEvaluations = async (req: any, res: any) => {
  try {
    const { attemptId } = req.params;
    const userId = req.user?.id;
    const isTeacher = req.user?.role === 'TEACHER';

    const attempt = await prisma.quizAttempt.findUnique({
      where: { id: attemptId },
      include: {
        user: true,
        quiz: true,
        responses: {
          include: { question: true }
        }
      }
    });

    if (!attempt) {
      return res.status(404).json({ error: 'Quiz attempt not found.' });
    }

    if (!isTeacher && attempt.userId !== userId) {
      return res.status(403).json({ error: 'Access denied.' });
    }

    let storedEval: {
      masteryProbability?: number;
      prerequisiteGaps?: string[];
      possibleGaps?: string[];
      topicMasteries?: Record<string, number>;
    } = {};

    if (attempt.evaluationJson) {
      try {
        storedEval = JSON.parse(attempt.evaluationJson);
      } catch {
        storedEval = {};
      }
    }

    if (typeof storedEval.masteryProbability !== 'number') {
      try {
        const freshEval = await AdaptiveService.evaluateQuiz({
          userId: attempt.userId,
          answers: attempt.responses.map(r => ({
            questionId: r.questionId,
            topicId: attempt.quiz.topicId,
            isCorrect: r.selectedAnswer === r.question.correctAnswer,
            timeSpent: r.timeSpent,
            answerChanges: r.answerChanges,
            irtA: r.question.irtA,
            irtB: r.question.irtB,
            irtC: r.question.irtC
          }))
        });
        storedEval = {
          masteryProbability: freshEval.masteryProbability,
          prerequisiteGaps: freshEval.prerequisiteGaps,
          possibleGaps: freshEval.possibleGaps,
          topicMasteries: freshEval.topicMasteries
        };
      } catch {
        const questionsCount = attempt.responses.length || 1;
        storedEval = {
          masteryProbability: (attempt.score || 0) / questionsCount,
          prerequisiteGaps: []
        };
      }
    }

    const topicId = attempt.quiz.topicId;
    const topicCtx = await getTopicContext(topicId);
    const masteryByTopic = await getStudentTopicMastery(attempt.userId);

    // Knowledge-graph prerequisites with the student's own mastery of each.
    const prerequisites = await getPrerequisiteStatuses(attempt.userId, topicId, masteryByTopic);

    // "What to study" for the wrong answers. Cheap (a few DB reads, no LLM) and
    // depends on the student's *current* mastery, so it is recomputed on every
    // visit instead of being frozen into the cached tutor feedback.
    const withRecommendations = async <T extends { sources?: Record<string, any[]> }>(payload: T) => {
      const wrongQuestionIds = attempt.responses
        .filter(r => r.selectedAnswer !== r.question.correctAnswer)
        .map(r => r.questionId);
      const recs = await buildAttemptRecommendations({
        wrongQuestionIds,
        topic: { id: topicCtx.topicId, name: topicCtx.topicName, chapterName: topicCtx.chapterName },
        prerequisites,
        quizId: attempt.quizId
      });
      return { ...payload, ...recs };
    };

    // Cached tutor feedback from an earlier visit (LLM calls are slow).
    const cached = (storedEval as any).tutorFeedback as
      | { evaluations: Record<string, string>; sources: Record<string, any[]>; checkItems: Record<string, any> }
      | undefined;
    if (cached?.evaluations && Object.keys(cached.evaluations).length === attempt.responses.length) {
      return res.json(await withRecommendations(cached));
    }

    // Concept mastery for THIS topic: IRT per-topic mastery if the evaluator
    // produced one, else the overall IRT mastery for the attempt.
    const topicMasteries = storedEval.topicMasteries || {};
    const overallMastery = storedEval.masteryProbability ?? 0.5;
    const conceptMastery = typeof topicMasteries[topicId] === 'number' ? topicMasteries[topicId] : overallMastery;

    // IRT-detected domain gaps (topic IDs → names).
    const irtGapNames = await topicIdsToNames([
      ...(storedEval.prerequisiteGaps || []),
      ...(storedEval.possibleGaps || [])
    ].filter(id => id !== topicId));

    // Past attempts on this topic + when this one was answered: the tutor uses
    // them to avoid repeating an explanation that didn't help this student.
    const topicHistory = await getTopicAttemptHistory(attempt.userId, topicId);
    const attemptAt = attemptTime(attempt);

    const evaluations: Record<string, string> = {};
    const sources: Record<string, any[]> = {};
    const checkItems: Record<string, any> = {};
    let anyFallback = false;

    const evaluateOne = async (response: typeof attempt.responses[number]) => {
      const q = response.question;
      const isCorrect = response.selectedAnswer === q.correctAnswer;
      if (isCorrect) {
        const opts = optionsOf(q);
        const optText = opts[q.correctAnswer as keyof typeof opts];
        const label = optText ? `${q.correctAnswer}) ${optText}` : q.correctAnswer;
        evaluations[q.id] = `Correct — **${label}**. Solid grasp of this concept.`;
        sources[q.id] = [];
        return;
      }
      const result = await AdaptiveService.getDetailedEvaluation({
        userId: attempt.userId,
        questionText: q.text,
        options: optionsOf(q),
        selectedAnswer: response.selectedAnswer || 'None',
        correctAnswer: q.correctAnswer,
        isCorrect,
        currentTheta: attempt.user.theta,
        thetaSe: attempt.user.thetaSe,
        masteryProbability: conceptMastery,
        topicId,
        topicName: topicCtx.topicName,
        chapterName: topicCtx.chapterName,
        prerequisites,
        prerequisiteGaps: irtGapNames,
        // Bank id → exact question-bank match (teacher solution, IRT b, shared cache).
        questionId: q.bankQuestionId || q.id,
        attemptId: attempt.id,
        attemptAt,
        topicHistory
      });
      if (result.usedLlm === false) anyFallback = true;
      evaluations[q.id] = result.text;
      sources[q.id] = result.sources;
      if (result.checkItem) checkItems[q.id] = result.checkItem;
    };

    // Wrong answers first (they matter most), two at a time — Ollama queues
    // requests, so higher concurrency only adds timeouts.
    const ordered = [...attempt.responses].sort((x, y) =>
      Number(x.selectedAnswer === x.question.correctAnswer) - Number(y.selectedAnswer === y.question.correctAnswer)
    );
    const CONCURRENCY = 2;
    for (let i = 0; i < ordered.length; i += CONCURRENCY) {
      await Promise.all(ordered.slice(i, i + CONCURRENCY).map(evaluateOne));
    }

    const payload = { evaluations, sources, checkItems };
    // Don't freeze offline fallback text into the attempt: the next visit
    // should try the tutor again (the Python side caches what succeeded).
    if (!anyFallback) await prisma.quizAttempt.update({
      where: { id: attempt.id },
      data: { evaluationJson: JSON.stringify({ ...storedEval, tutorFeedback: payload }) }
    }).catch(err => console.warn('Could not cache tutor feedback:', err));

    return res.json(await withRecommendations(payload));
  } catch (error) {
    console.error('Failed to get attempt evaluations:', error);
    return res.status(500).json({ error: 'Failed to retrieve evaluations.' });
  }
};
