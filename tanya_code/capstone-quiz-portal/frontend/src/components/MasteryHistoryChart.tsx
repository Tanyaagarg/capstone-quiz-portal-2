import React, { useEffect, useMemo, useState } from 'react';
import client from '../api/client';

interface MasteryPoint {
  at: string;
  pKnown: number;
  kind: 'start' | 'attempt';
  itemsAnswered?: number;
  correctAnswers?: number;
}
interface TopicHistory {
  topicId: string;
  topicName: string;
  chapterName: string;
  startSeededFromIrt: boolean;
  current: number;
  status: string;
  points: MasteryPoint[];
}
interface HistoryResponse { masteryThreshold: number; topics: TopicHistory[] }

// Chart roles (light theme; series colour validated against white).
const C = {
  surface: '#FFFFFF',
  series: '#257de0',
  grid: 'rgba(21,23,28,0.08)',
  axisText: 'var(--ink-muted)',
  text: 'var(--ink)',
  reference: 'var(--ink-faint)'
};

const W = 900;
const H = 260;
const M = { top: 16, right: 72, bottom: 36, left: 44 };
const IW = W - M.left - M.right;
const IH = H - M.top - M.bottom;

const pct = (v: number) => Math.round(v * 100);
const fmtDate = (iso: string) =>
  new Date(iso).toLocaleString(undefined, { month: 'short', day: 'numeric', hour: '2-digit', minute: '2-digit' });
const xLabel = (p: MasteryPoint, i: number) => (p.kind === 'start' ? 'Start' : `Attempt ${i}`);

/**
 * BKT mastery over time for one topic at a time: P(known) before the first
 * attempt (IRT-seeded) and after each completed attempt.
 * `url` defaults to the signed-in student's history.
 */
const MasteryHistoryChart: React.FC<{ url?: string }> = ({ url = '/mastery/history/me' }) => {
  const [data, setData] = useState<HistoryResponse | null>(null);
  const [topicId, setTopicId] = useState('');
  const [hover, setHover] = useState<number | null>(null);
  const [showTable, setShowTable] = useState(false);

  useEffect(() => {
    client.get(url).then(res => {
      setData(res.data);
      setTopicId(res.data.topics[0]?.topicId ?? '');
    }).catch(() => setData(null));
  }, [url]);

  const topic = useMemo(() => data?.topics.find(t => t.topicId === topicId) ?? null, [data, topicId]);

  const card: React.CSSProperties = {
    background: C.surface, border: '1px solid var(--border)', borderRadius: '14px',
    padding: '16px 20px', marginBottom: '28px', boxShadow: 'var(--shadow-sm)'
  };
  const heading = (
    <div style={{ fontSize: '11px', fontWeight: 700, color: 'var(--ink-muted)', textTransform: 'uppercase', letterSpacing: '0.06em' }}>
      Mastery over time (BKT)
    </div>
  );

  if (!data) return null;
  if (!topic) {
    return (
      <div style={card}>
        {heading}
        <div style={{ fontSize: '13px', color: 'var(--ink-muted)', marginTop: '8px' }}>
          Your mastery history appears here after your first quiz.
        </div>
      </div>
    );
  }

  const pts = topic.points;
  const threshold = data.masteryThreshold;
  const x = (i: number) => M.left + (pts.length === 1 ? IW / 2 : (i * IW) / (pts.length - 1));
  const y = (v: number) => M.top + (1 - v) * IH;
  const line = pts.map((p, i) => `${i ? 'L' : 'M'}${x(i).toFixed(1)},${y(p.pKnown).toFixed(1)}`).join(' ');
  const band = pts.length > 1 ? IW / (pts.length - 1) : IW;
  const last = pts.length - 1;
  const hp = hover !== null ? pts[hover] : null;

  return (
    <div style={card}>
      {/* Filter row */}
      <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', gap: '12px', flexWrap: 'wrap', marginBottom: '8px' }}>
        {heading}
        <div style={{ display: 'flex', gap: '8px', alignItems: 'center' }}>
          <label htmlFor="mastery-topic" style={{ fontSize: '12px', color: 'var(--ink-muted)' }}>Topic</label>
          <select
            id="mastery-topic"
            value={topicId}
            onChange={e => { setTopicId(e.target.value); setHover(null); }}
            style={{ fontSize: '13px', padding: '4px 8px', borderRadius: '8px', border: '1px solid var(--border)', maxWidth: '380px' }}
          >
            {data.topics.map(t => (
              <option key={t.topicId} value={t.topicId}>{t.topicName} ({pct(t.current)}%)</option>
            ))}
          </select>
          <button
            type="button"
            className="btn"
            onClick={() => setShowTable(s => !s)}
            aria-pressed={showTable}
            style={{ padding: '4px 10px', fontSize: '12px' }}
          >
            {showTable ? 'Chart' : 'Table'}
          </button>
        </div>
      </div>

      <div style={{ fontSize: '13px', color: 'var(--ink-muted)', marginBottom: '6px' }}>
        {topic.chapterName} · now <strong style={{ color: C.text }}>{pct(topic.current)}%</strong>
        {topic.startSeededFromIrt ? ' · starting point estimated from your IRT ability' : ''}
      </div>

      {showTable ? (
        <table style={{ width: '100%', borderCollapse: 'collapse', fontSize: '13px' }}>
          <thead>
            <tr style={{ textAlign: 'left', color: 'var(--ink-muted)' }}>
              <th style={{ padding: '6px 4px' }}>Point</th>
              <th style={{ padding: '6px 4px' }}>When</th>
              <th style={{ padding: '6px 4px' }}>Correct</th>
              <th style={{ padding: '6px 4px', textAlign: 'right' }}>Mastery</th>
            </tr>
          </thead>
          <tbody>
            {pts.map((p, i) => (
              <tr key={i} style={{ borderTop: '1px solid var(--border)', color: C.text }}>
                <td style={{ padding: '6px 4px' }}>{xLabel(p, i)}</td>
                <td style={{ padding: '6px 4px' }}>{fmtDate(p.at)}</td>
                <td style={{ padding: '6px 4px' }}>{p.kind === 'attempt' ? `${p.correctAnswers}/${p.itemsAnswered}` : '—'}</td>
                <td style={{ padding: '6px 4px', textAlign: 'right', fontVariantNumeric: 'tabular-nums' }}>{pct(p.pKnown)}%</td>
              </tr>
            ))}
          </tbody>
        </table>
      ) : (
        <div style={{ position: 'relative' }}>
          <svg
            viewBox={`0 0 ${W} ${H}`}
            width="100%"
            role="img"
            aria-label={`${topic.topicName}: mastery ${pts.map((p, i) => `${xLabel(p, i)} ${pct(p.pKnown)}%`).join(', ')}`}
            onPointerLeave={() => setHover(null)}
            style={{ display: 'block', overflow: 'visible' }}
          >
            {/* Recessive grid + y axis labels */}
            {[0, 0.25, 0.5, 0.75, 1].map(v => (
              <g key={v}>
                <line x1={M.left} x2={M.left + IW} y1={y(v)} y2={y(v)} stroke={C.grid} strokeWidth={1} />
                <text x={M.left - 8} y={y(v)} dy="0.32em" textAnchor="end" fontSize="11" fill={C.axisText}>{pct(v)}%</text>
              </g>
            ))}

            {/* Mastery threshold reference */}
            <line x1={M.left} x2={M.left + IW} y1={y(threshold)} y2={y(threshold)} stroke={C.reference} strokeWidth={1} strokeDasharray="4 4" />
            <text x={M.left + IW + 6} y={y(threshold)} dy="0.32em" fontSize="11" fill={C.axisText}>Mastered</text>

            {/* X labels (thinned when crowded) */}
            {pts.map((p, i) => (pts.length <= 8 || i === 0 || i === last || i % Math.ceil(pts.length / 8) === 0) && (
              <text key={i} x={x(i)} y={H - 12} textAnchor="middle" fontSize="11" fill={C.axisText}>
                {p.kind === 'start' ? 'Start' : `#${i}`}
              </text>
            ))}

            {/* Crosshair */}
            {hover !== null && (
              <line x1={x(hover)} x2={x(hover)} y1={M.top} y2={M.top + IH} stroke={C.axisText} strokeWidth={1} opacity={0.4} />
            )}

            {/* Series */}
            <path d={line} fill="none" stroke={C.series} strokeWidth={2} strokeLinejoin="round" strokeLinecap="round" />
            {pts.map((p, i) => (
              <circle
                key={i}
                cx={x(i)}
                cy={y(p.pKnown)}
                r={hover === i ? 5.5 : 4}
                // the starting estimate is hollow: it is a prior, not a measurement
                fill={p.kind === 'start' ? C.surface : C.series}
                stroke={p.kind === 'start' ? C.series : C.surface}
                strokeWidth={2}
              />
            ))}

            {/* Direct label on the latest value */}
            <text x={x(last) + 8} y={y(pts[last].pKnown)} dy="0.32em" fontSize="12" fontWeight={700} fill={C.text}>
              {pct(pts[last].pKnown)}%
            </text>

            {/* Hit targets: one band per point, wider than the mark */}
            {pts.map((p, i) => (
              <rect
                key={i}
                x={x(i) - band / 2}
                y={M.top}
                width={band}
                height={IH}
                fill="transparent"
                tabIndex={0}
                aria-label={`${xLabel(p, i)}: ${pct(p.pKnown)}%`}
                onPointerMove={() => setHover(i)}
                onFocus={() => setHover(i)}
                onBlur={() => setHover(null)}
                style={{ outline: 'none' }}
              />
            ))}
          </svg>

          {hp && hover !== null && (
            <div
              role="status"
              style={{
                position: 'absolute',
                left: `${(x(hover) / W) * 100}%`,
                top: 0,
                transform: `translateX(${hover > pts.length / 2 ? 'calc(-100% - 10px)' : '10px'})`,
                background: '#FFFFFF', border: '1px solid var(--border)', borderRadius: '8px',
                boxShadow: 'var(--shadow-sm)', padding: '8px 10px', fontSize: '12px',
                pointerEvents: 'none', whiteSpace: 'nowrap', color: C.text
              }}
            >
              <div style={{ display: 'flex', alignItems: 'center', gap: '6px' }}>
                <span style={{ width: '12px', height: '2px', background: C.series, display: 'inline-block' }} />
                <strong style={{ fontSize: '14px' }}>{pct(hp.pKnown)}%</strong>
                <span style={{ color: 'var(--ink-muted)' }}>mastery</span>
              </div>
              <div style={{ color: 'var(--ink-muted)', marginTop: '2px' }}>
                {xLabel(hp, hover)} · {fmtDate(hp.at)}
              </div>
              {hp.kind === 'attempt'
                ? <div style={{ color: 'var(--ink-muted)' }}>{hp.correctAnswers}/{hp.itemsAnswered} correct</div>
                : <div style={{ color: 'var(--ink-muted)' }}>{topic.startSeededFromIrt ? 'Estimated from IRT ability' : 'Stored estimate'}</div>}
            </div>
          )}
        </div>
      )}
    </div>
  );
};

export default MasteryHistoryChart;
