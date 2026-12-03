import { Response } from 'express';
import prisma from '../config/db';
import { AuthRequest } from '../middleware/auth';
import {
  getTopicMasteryMap,
  getClassTopicMasteryMap,
  graphStatus,
  toPercent,
  TopicMasteryValue
} from '../services/topicMasteryService';

/** Node fields shared by the class and student graphs (mastery in %). */
function masteryFields(m: TopicMasteryValue | undefined) {
  return {
    mastery: m ? toPercent(m.value) : null,
    status: graphStatus(m),
    masterySource: m ? m.source : null
  };
}

export const getKnowledgeGraph = async (req: AuthRequest, res: Response) => {
  try {
    const topics = await prisma.topic.findMany({
      include: {
        chapter: true,
        prerequisites: { include: { prerequisite: true } },
        quizzes: { include: { _count: { select: { questions: true } } } }
      }
    });
    const classMastery = await getClassTopicMasteryMap();

    const nodes = topics.map((topic) => {
      const quizCount = topic.quizzes.length;
      return {
        data: {
          id: topic.id,
          label: topic.name,
          chapter: topic.chapter.name,
          ...masteryFields(classMastery.get(topic.id)),
          quizCount,
          importance: Math.min(0.3 + quizCount * 0.15, 1.0)
        }
      };
    });

    const edges: any[] = [];
    topics.forEach((topic) => {
      topic.prerequisites.forEach((prereq) => {
        edges.push({
          data: {
            id: `${prereq.prerequisiteId}->${topic.id}`,
            source: prereq.prerequisiteId,
            target: topic.id
          }
        });
      });
    });

    const students = await prisma.user.findMany({ where: { role: 'STUDENT' } });
    return res.json({
      nodes,
      edges,
      students: students.map((s) => ({ id: s.id, username: s.username, email: s.email }))
    });
  } catch (error) {
    console.error('Knowledge graph error:', error);
    return res.status(500).json({ error: 'Failed to build knowledge graph.' });
  }
};

export const getStudentKnowledgeGraph = async (req: AuthRequest, res: Response) => {
  try {
    const { studentId } = req.params;
    const student = await prisma.user.findUnique({
      where: { id: studentId },
      select: { id: true, username: true, email: true }
    });
    if (!student) return res.status(404).json({ error: 'Student not found.' });

    const topics = await prisma.topic.findMany({
      include: {
        chapter: true,
        prerequisites: true,
        quizzes: { include: { _count: { select: { questions: true } } } }
      }
    });
    const studentMastery = await getTopicMasteryMap(studentId);

    const nodes = topics.map((topic) => {
      const quizCount = topic.quizzes.length;
      return {
        data: {
          id: topic.id,
          label: topic.name,
          chapter: topic.chapter.name,
          ...masteryFields(studentMastery.get(topic.id)),
          quizCount,
          importance: Math.min(0.3 + quizCount * 0.15, 1.0)
        }
      };
    });

    const edges: any[] = [];
    topics.forEach((topic) => {
      topic.prerequisites.forEach((prereq) => {
        edges.push({
          data: {
            id: `${prereq.prerequisiteId}->${topic.id}`,
            source: prereq.prerequisiteId,
            target: topic.id
          }
        });
      });
    });

    const weakTopics = nodes
      .filter((n) => n.data.status === 'weak')
      .map((n) => ({ id: n.data.id, label: n.data.label, mastery: n.data.mastery }));

    return res.json({ nodes, edges, student, weakTopics });
  } catch (error) {
    console.error('Student knowledge graph error:', error);
    return res.status(500).json({ error: 'Failed to build student knowledge graph.' });
  }
};
