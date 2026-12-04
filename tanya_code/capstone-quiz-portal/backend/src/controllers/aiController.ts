import { Response } from 'express';
import prisma from '../config/db';
import { AuthRequest } from '../middleware/auth';
import { AdaptiveService } from '../services/adaptiveService';
import {
  getTopicContext,
  getStudentTopicMastery,
  getPrerequisiteStatuses,
  getRecentChat,
  optionsOf
} from '../services/tutorContextService';

export const getChatHistory = async (req: AuthRequest, res: Response) => {
  try {
    const userId = req.user?.id;
    if (!userId) return res.status(401).json({ error: 'Unauthorized' });

    const messages = await prisma.aiChatMessage.findMany({
      where: { userId },
      orderBy: { createdAt: 'asc' }
    });

    return res.json(messages);
  } catch (error) {
    console.error('Error fetching chat history:', error);
    return res.status(500).json({ error: 'Failed to retrieve AI tutor chat logs.' });
  }
};

/**
 * POST /ai/ask and /ai-tutor/chat
 * body: { message, topicId?, questionId?, questionText?, mode?: 'chat'|'hint', hintLevel?, topicMastery? }
 *
 * Ability (theta) always comes from the database, never from the client.
 * For hints the correct answer is looked up server-side by questionId so the
 * tutor can aim the hint without the client ever seeing the answer.
 */
export const askTutor = async (req: AuthRequest, res: Response) => {
  try {
    const userId = req.user?.id;
    const { message, topicId, questionId, questionText, hintLevel, topicMastery } = req.body;
    const mode: 'chat' | 'hint' = req.body.mode === 'hint' ? 'hint' : 'chat';

    if (!userId) return res.status(401).json({ error: 'Unauthorized' });
    if (!message || !message.trim()) {
      return res.status(400).json({ error: 'Message cannot be empty.' });
    }
    const query = message.trim();

    // History is read before logging this message so it isn't duplicated.
    const history = mode === 'chat' ? await getRecentChat(userId, 6) : [];

    const userMessage = await prisma.aiChatMessage.create({
      data: { userId, message: query, sender: 'USER' }
    });

    // ── Student context ─────────────────────────────────────────────────────
    const user = await prisma.user.findUnique({ where: { id: userId }, select: { theta: true, thetaSe: true } });

    let question: Awaited<ReturnType<typeof prisma.question.findUnique>> = null;
    if (questionId) {
      question = await prisma.question.findUnique({ where: { id: questionId } });
    }
    const quizTopicId = question
      ? (await prisma.quiz.findUnique({ where: { id: question.quizId }, select: { topicId: true } }))?.topicId
      : undefined;
    const topicCtx = await getTopicContext(quizTopicId || topicId);

    const masteryByTopic = await getStudentTopicMastery(userId);
    let masteryProbability = 0.5;
    if (topicCtx.topicId && masteryByTopic.has(topicCtx.topicId)) {
      masteryProbability = masteryByTopic.get(topicCtx.topicId)!;
    } else if (typeof topicMastery === 'number' && topicMastery > 0) {
      masteryProbability = topicMastery > 1 ? topicMastery / 100 : topicMastery;
    }
    const prerequisites = await getPrerequisiteStatuses(userId, topicCtx.topicId, masteryByTopic);

    const result = await AdaptiveService.getGroundedExplanation({
      userId,
      mode,
      topicId: topicCtx.topicId || undefined,
      topicName: topicCtx.topicName,
      chapterName: topicCtx.chapterName,
      questionId: question ? (question.bankQuestionId || question.id) : undefined,
      questionText: question?.text || questionText || '',
      options: question ? optionsOf(question) : undefined,
      correctAnswer: mode === 'hint' ? question?.correctAnswer : undefined,
      userQuery: query,
      hintLevel: typeof hintLevel === 'number' ? Math.max(1, Math.min(3, hintLevel)) : 1,
      currentTheta: user?.theta ?? 0,
      thetaSe: user?.thetaSe ?? undefined,
      masteryProbability,
      prerequisites,
      history
    });

    const aiMessage = await prisma.aiChatMessage.create({
      data: { userId, message: result.text, sender: 'AI' }
    });

    return res.json({
      userMessage,
      aiMessage,
      sources: result.sources,
      checkItem: result.checkItem || null
    });
  } catch (error) {
    console.error('AI Tutor conversation error:', error);
    return res.status(500).json({ error: 'Failed to communicate with AI Tutor.' });
  }
};
