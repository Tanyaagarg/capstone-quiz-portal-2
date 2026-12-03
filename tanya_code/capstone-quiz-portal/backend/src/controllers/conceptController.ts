import { Response } from 'express';
import { AuthRequest } from '../middleware/auth';
import { getTopicConcepts, getConceptGraph } from '../services/conceptService';

// GET /concepts/topic/:topicId — a student also gets mastery of prerequisite topics
export const getConceptsForTopic = async (req: AuthRequest, res: Response) => {
  try {
    const userId = req.user?.role === 'STUDENT' ? req.user.id : undefined;
    return res.json(await getTopicConcepts(req.params.topicId, userId));
  } catch (error) {
    console.error('Concepts error:', error);
    return res.status(500).json({ error: 'Failed to load concepts.' });
  }
};

// GET /concepts/graph
export const getConceptGraphHandler = async (_req: AuthRequest, res: Response) => {
  try {
    return res.json(await getConceptGraph());
  } catch (error) {
    console.error('Concept graph error:', error);
    return res.status(500).json({ error: 'Failed to load concept graph.' });
  }
};
