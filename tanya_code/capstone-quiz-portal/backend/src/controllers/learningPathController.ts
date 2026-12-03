import { Response } from 'express';
import { AuthRequest } from '../middleware/auth';
import { getLearningPath, getRecommendations, getNextQuizRecommendations } from '../services/learningPathService';

// GET /learning-path/me/:topicId  (student) and /learning-path/student/:studentId/:topicId (teacher)
export const getTopicLearningPath = async (req: AuthRequest, res: Response) => {
  try {
    const userId = req.params.studentId || req.user?.id;
    if (!userId) return res.status(401).json({ error: 'Unauthorized' });
    const path = await getLearningPath(userId, req.params.topicId);
    if (!path) return res.status(404).json({ error: 'Topic not found.' });
    return res.json(path);
  } catch (error) {
    console.error('Learning path error:', error);
    return res.status(500).json({ error: 'Failed to build learning path.' });
  }
};

// GET /learning-path/me  (student) and /learning-path/student/:studentId (teacher)
export const getLearningRecommendations = async (req: AuthRequest, res: Response) => {
  try {
    const userId = req.params.studentId || req.user?.id;
    if (!userId) return res.status(401).json({ error: 'Unauthorized' });
    return res.json(await getRecommendations(userId));
  } catch (error) {
    console.error('Learning recommendations error:', error);
    return res.status(500).json({ error: 'Failed to build recommendations.' });
  }
};

// GET /next-quiz/me  (student) and /next-quiz/student/:studentId (teacher)
export const getNextQuiz = async (req: AuthRequest, res: Response) => {
  try {
    const userId = req.params.studentId || req.user?.id;
    if (!userId) return res.status(401).json({ error: 'Unauthorized' });
    return res.json(await getNextQuizRecommendations(userId));
  } catch (error) {
    console.error('Next quiz error:', error);
    return res.status(500).json({ error: 'Failed to recommend a quiz.' });
  }
};
