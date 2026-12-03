import React, { useEffect, useState } from 'react';
import { Link } from 'react-router-dom';
import client from '../api/client';

interface Step { topicId: string; topicName: string; role: 'prerequisite' | 'target'; masteryPercent: number | null }
interface Because { topicId: string; topicName: string; masteryPercent: number | null }
interface Recs { next: Step | null; because: Because | null }

/**
 * Dashboard card: the next topic to study, from the multi-hop learning path of
 * the student's weakest topic (BKT mastery). Hidden until there is something
 * to recommend.
 */
const RecommendedNext: React.FC = () => {
  const [recs, setRecs] = useState<Recs | null>(null);

  useEffect(() => {
    client.get('/learning-path/me').then(res => setRecs(res.data)).catch(() => setRecs(null));
  }, []);

  if (!recs?.next || !recs.because) return null;
  const { next, because } = recs;
  const isPrereq = next.role === 'prerequisite';

  return (
    <div style={{
      background: '#FFFFFF', border: '1px solid var(--border)', borderRadius: '14px',
      padding: '16px 20px', marginBottom: '28px', boxShadow: 'var(--shadow-sm)',
      display: 'flex', justifyContent: 'space-between', alignItems: 'center', gap: '16px', flexWrap: 'wrap'
    }}>
      <div>
        <div style={{ fontSize: '11px', fontWeight: 700, color: 'var(--ink-muted)', textTransform: 'uppercase', letterSpacing: '0.06em', marginBottom: '4px' }}>
          Recommended next
        </div>
        <div style={{ fontSize: '15px', fontWeight: 700, color: 'var(--ink)' }}>{next.topicName}</div>
        <div style={{ fontSize: '13px', color: 'var(--ink-muted)', marginTop: '2px' }}>
          {isPrereq
            ? <>Builds the base for <strong>{because.topicName}</strong> ({because.masteryPercent ?? 0}% mastery)
                {next.masteryPercent === null ? ' — not assessed yet' : ` — currently ${next.masteryPercent}%`}.</>
            : <>Your weakest topic ({next.masteryPercent ?? 0}% mastery); its prerequisites are in place.</>}
        </div>
      </div>
      <Link to={`/student/study/${next.topicId}`} className="btn btn-primary" style={{ padding: '9px 20px' }}>
        Study it
      </Link>
    </div>
  );
};

export default RecommendedNext;
