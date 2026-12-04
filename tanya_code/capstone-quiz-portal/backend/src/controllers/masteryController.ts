import { Response } from 'express';
import { AuthRequest } from '../middleware/auth';
import { getMasteryHistory } from '../services/topicMasteryService';

// GET /mastery/history/me (student) and /mastery/history/student/:studentId (teacher)
export const getMasteryHistoryHandler = async (req: AuthRequest, res: Response) => {
  try {
    const userId = req.params.studentId || req.user?.id;
    if (!userId) return res.status(401).json({ error: 'Unauthorized' });
    return res.json(await getMasteryHistory(userId));
  } catch (error) {
    console.error('Mastery history error:', error);
    return res.status(500).json({ error: 'Failed to load mastery history.' });
  }
};
