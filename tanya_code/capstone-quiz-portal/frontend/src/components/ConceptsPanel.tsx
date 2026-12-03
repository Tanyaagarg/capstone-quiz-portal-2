import React, { useEffect, useState } from 'react';
import { Link } from 'react-router-dom';
import client from '../api/client';

interface BuildsOn {
  code: string;
  name: string;
  topicId: string;
  topicName: string;
  otherTopic: boolean;
  topicMasteryPercent: number | null;
}
interface Concept {
  code: string;
  name: string;
  ncertSection: string | null;
  description: string | null;
  formula: string | null;
  unit: string | null;
  misconception: string | null;
  masteryPercent: number | null;
  masteryStatus: string | null;
  attemptCount?: number;
  buildsOn: BuildsOn[];
}

/**
 * Concept layer for one topic (from the curriculum knowledge graph): the
 * concepts in teaching order, what each builds on — including concepts from
 * other topics — and the common misconception to watch for.
 */
const ConceptsPanel: React.FC<{ topicId: string }> = ({ topicId }) => {
  const [concepts, setConcepts] = useState<Concept[]>([]);
  const [open, setOpen] = useState(false);

  useEffect(() => {
    let alive = true;
    client.get(`/concepts/topic/${topicId}`)
      .then(res => { if (alive) setConcepts(res.data.concepts || []); })
      .catch(() => { if (alive) setConcepts([]); });
    return () => { alive = false; };
  }, [topicId]);

  if (concepts.length === 0) return null;

  const muted: React.CSSProperties = { color: 'var(--ink-muted)' };

  return (
    <div style={{
      background: '#FFFFFF', border: '1px solid var(--border)', borderRadius: '14px',
      marginBottom: '16px', boxShadow: 'var(--shadow-sm)', overflow: 'hidden'
    }}>
      <button
        type="button"
        onClick={() => setOpen(o => !o)}
        aria-expanded={open}
        style={{
          width: '100%', display: 'flex', justifyContent: 'space-between', alignItems: 'center',
          padding: '14px 18px', background: 'none', border: 'none', cursor: 'pointer', textAlign: 'left'
        }}
      >
        <span style={{ fontSize: '11px', fontWeight: 700, color: 'var(--ink-muted)', textTransform: 'uppercase', letterSpacing: '0.06em' }}>
          Concepts in this topic ({concepts.length})
        </span>
        <span style={{ fontSize: '12px', ...muted }}>{open ? 'Hide' : 'Show'}</span>
      </button>

      {open && (
        <ol style={{ margin: 0, padding: '0 18px 14px 38px', display: 'flex', flexDirection: 'column', gap: '12px' }}>
          {concepts.map(c => (
            <li key={c.code} style={{ fontSize: '13px', color: 'var(--ink)' }}>
              <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', gap: '12px', flexWrap: 'wrap' }}>
                <div>
                  <strong>{c.name}</strong>
                  <span style={{ ...muted, marginLeft: '6px', fontSize: '12px' }}>
                    {c.code}{c.ncertSection ? ` · NCERT ${c.ncertSection}` : ''}
                  </span>
                </div>
                {c.masteryPercent !== null ? (
                  <div style={{ display: 'flex', alignItems: 'center', gap: '8px', minWidth: '130px' }}>
                    <div style={{ width: '76px', height: '6px', background: 'var(--paper-2)', borderRadius: '999px', overflow: 'hidden', border: '1px solid var(--border)' }}>
                      <div style={{
                        width: `${Math.max(4, Math.min(100, c.masteryPercent))}%`,
                        height: '100%',
                        background: c.masteryPercent >= 85 ? '#047857' : c.masteryPercent >= 50 ? '#b45309' : '#b91c1c'
                      }} />
                    </div>
                    <span style={{ fontSize: '12px', fontWeight: 700, color: c.masteryPercent >= 85 ? '#047857' : c.masteryPercent >= 50 ? '#b45309' : '#b91c1c' }}>
                      {c.masteryPercent}%
                    </span>
                  </div>
                ) : (
                  <span style={{ ...muted, fontSize: '12px' }}>not assessed</span>
                )}
              </div>
              {c.description && <div style={{ ...muted, marginTop: '2px' }}>{c.description}</div>}
              {(c.formula || c.unit) && (
                <div style={{ marginTop: '2px' }}>
                  {c.formula && <code style={{ fontSize: '12px' }}>{c.formula}</code>}
                  {c.formula && c.unit && <span style={muted}> · </span>}
                  {c.unit && <span style={muted}>{c.unit}</span>}
                </div>
              )}
              {c.buildsOn.length > 0 && (
                <div style={{ marginTop: '4px', display: 'flex', flexWrap: 'wrap', gap: '6px', alignItems: 'center' }}>
                  <span style={{ ...muted, fontSize: '12px' }}>Builds on</span>
                  {c.buildsOn.map(p => {
                    const chip: React.CSSProperties = {
                      fontSize: '12px', padding: '2px 8px', borderRadius: '999px',
                      border: '1px solid var(--border)', background: 'var(--paper-2)', color: 'var(--ink)'
                    };
                    return p.otherTopic ? (
                      <Link key={p.code} to={`/student/study/${p.topicId}`} style={{ ...chip, textDecoration: 'none' }}
                        title={`From "${p.topicName}"`}>
                        {p.name} ↗ <span style={muted}>
                          {p.topicName}{p.topicMasteryPercent !== null ? ` · ${p.topicMasteryPercent}%` : ''}
                        </span>
                      </Link>
                    ) : (
                      <span key={p.code} style={chip}>{p.name}</span>
                    );
                  })}
                </div>
              )}
              {c.misconception && (
                <div style={{ marginTop: '4px', fontSize: '12px' }}>
                  <span style={{ fontWeight: 700 }}>Common mistake: </span>
                  <span style={muted}>{c.misconception}</span>
                </div>
              )}
            </li>
          ))}
        </ol>
      )}
    </div>
  );
};

export default ConceptsPanel;
