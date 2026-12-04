import React, { useEffect, useState } from 'react';
import { Link } from 'react-router-dom';
import client from '../api/client';

interface QuizRec {
  quizId: string;
  quizTitle: string;
  topicId: string;
  topicName: string;
  chapterName: string;
  adaptive: boolean;
  reason: string;
  expectedCorrectPercent: number;
}
interface NextQuiz { theta: number; recommendations: QuizRec[] }

/**
 * Dashboard card: the next quiz to take, ranked by IRT information at the
 * student's θ times BKT need, only among topics whose prerequisites are in
 * place. Hidden when there is nothing to recommend.
 */
const RecommendedNext: React.FC = () => {
  const [data, setData] = useState<NextQuiz | null>(null);

  useEffect(() => {
    client.get('/next-quiz/me').then(res => setData(res.data)).catch(() => setData(null));
  }, []);

  const [top, ...rest] = data?.recommendations ?? [];
  if (!top) return null;

  return (
    <div style={{
      background: '#FFFFFF', border: '1px solid var(--border)', borderRadius: '14px',
      padding: '16px 20px', marginBottom: '28px', boxShadow: 'var(--shadow-sm)'
    }}>
      <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', gap: '16px', flexWrap: 'wrap' }}>
        <div style={{ flex: 1, minWidth: '240px' }}>
          <div style={{ fontSize: '11px', fontWeight: 700, color: 'var(--ink-muted)', textTransform: 'uppercase', letterSpacing: '0.06em', marginBottom: '4px' }}>
            Recommended next quiz
          </div>
          <div style={{ fontSize: '15px', fontWeight: 700, color: 'var(--ink)' }}>
            {top.topicName}
            <span style={{ fontSize: '12px', fontWeight: 500, color: 'var(--ink-muted)', marginLeft: '8px' }}>{top.chapterName}</span>
          </div>
          <div style={{ fontSize: '13px', color: 'var(--ink-muted)', marginTop: '2px' }}>{top.reason}.</div>
        </div>
        <div style={{ display: 'flex', gap: '8px', flexShrink: 0 }}>
          <Link to={`/student/study/${top.topicId}`} className="btn" style={{ padding: '9px 16px' }}>Study</Link>
          <Link to={`/student/quiz/${top.quizId}`} className="btn btn-primary" style={{ padding: '9px 20px' }}>
            Start {top.adaptive ? 'adaptive ' : ''}quiz
          </Link>
        </div>
      </div>
      {rest.length > 0 && (
        <div style={{ fontSize: '12px', color: 'var(--ink-muted)', marginTop: '10px' }}>
          Also good next:{' '}
          {rest.map((r, i) => (
            <React.Fragment key={r.quizId}>
              {i > 0 && ' · '}
              <Link to={`/student/study/${r.topicId}`} style={{ color: 'inherit' }}>{r.topicName}</Link>
            </React.Fragment>
          ))}
        </div>
      )}
    </div>
  );
};

export default RecommendedNext;
