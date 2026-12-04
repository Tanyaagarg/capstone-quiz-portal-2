import React, { useEffect, useState } from 'react';
import { Link } from 'react-router-dom';
import client from '../api/client';

interface PathStep {
  topicId: string;
  topicName: string;
  chapterName: string;
  role: 'prerequisite' | 'target';
  masteryPercent: number | null;
  reason: string;
}

interface LearningPath {
  target: { topicId: string; topicName: string };
  readyForTarget: boolean;
  weakestUpstream: (PathStep & { reason: 'lowest_mastery' | 'not_assessed'; depth: number }) | null;
  path: PathStep[];
  upstream: { topicId: string }[];
}

/**
 * "Before this topic": the multi-hop prerequisite path for one topic, from the
 * student's BKT mastery. Hidden for topics with no prerequisites.
 */
const LearningPathPanel: React.FC<{ topicId: string }> = ({ topicId }) => {
  const [data, setData] = useState<LearningPath | null>(null);

  useEffect(() => {
    let alive = true;
    client.get(`/learning-path/me/${topicId}`)
      .then(res => { if (alive) setData(res.data); })
      .catch(() => { if (alive) setData(null); });
    return () => { alive = false; };
  }, [topicId]);

  if (!data || data.upstream.length === 0) return null;

  const box: React.CSSProperties = {
    background: '#FFFFFF', border: '1px solid var(--border)', borderRadius: '14px',
    padding: '14px 18px', marginBottom: '16px', boxShadow: 'var(--shadow-sm)'
  };
  const label: React.CSSProperties = {
    fontSize: '11px', fontWeight: 700, color: 'var(--ink-muted)',
    textTransform: 'uppercase', letterSpacing: '0.06em'
  };

  if (data.readyForTarget) {
    return (
      <div style={{ ...box, display: 'flex', alignItems: 'center', gap: '10px' }}>
        <span style={label}>Learning path</span>
        <span style={{ fontSize: '13px', color: 'var(--ink)' }}>
          All {data.upstream.length} prerequisite topic{data.upstream.length > 1 ? 's are' : ' is'} in place.
        </span>
      </div>
    );
  }

  const weakest = data.weakestUpstream;
  return (
    <div style={box}>
      <div style={{ ...label, marginBottom: '8px' }}>Learning path — study these first</div>
      {weakest && (
        <div style={{ fontSize: '13px', color: 'var(--ink)', marginBottom: '10px' }}>
          {weakest.reason === 'lowest_mastery'
            ? <>Weakest upstream topic: <strong>{weakest.topicName}</strong> ({weakest.masteryPercent}% mastery
              {weakest.depth > 1 ? `, ${weakest.depth} steps back` : ''}).</>
            : <>Not assessed yet: <strong>{weakest.topicName}</strong>, the most basic topic this one builds on.</>}
        </div>
      )}
      <ol style={{ margin: 0, paddingLeft: '20px', display: 'flex', flexDirection: 'column', gap: '4px' }}>
        {data.path.map(step => (
          <li key={step.topicId} style={{ fontSize: '13px', color: 'var(--ink)' }}>
            {step.role === 'target'
              ? <strong>{step.topicName} (this topic)</strong>
              : <Link to={`/student/study/${step.topicId}`} style={{ color: 'inherit', fontWeight: step.topicId === weakest?.topicId ? 700 : 500 }}>
                  {step.topicName}
                </Link>}
            {step.role === 'prerequisite' && (
              <span style={{ color: 'var(--ink-muted)', marginLeft: '6px' }}>
                {step.masteryPercent === null ? 'not assessed' : `${step.masteryPercent}%`}
              </span>
            )}
          </li>
        ))}
      </ol>
    </div>
  );
};

export default LearningPathPanel;
