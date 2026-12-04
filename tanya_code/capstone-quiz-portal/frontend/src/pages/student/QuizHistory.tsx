import React, { useEffect, useMemo, useState } from 'react';
import { useNavigate } from 'react-router-dom';
import client from '../../api/client';

interface AttemptSummary {
  attemptId: string;
  quizId: string;
  quizTitle: string;
  topicName: string;
  chapterName?: string;
  adaptive?: boolean;
  score: number;
  totalQuestions: number;
  percentage: number;
  timeSpent?: number | null;
  date: string;
  hasAiFeedback?: boolean;
}

function masteryColor(pct: number): string {
  if (pct >= 80) return 'var(--mastery-100)';
  if (pct >= 60) return 'var(--mastery-80)';
  if (pct >= 40) return 'var(--mastery-60)';
  if (pct >= 20) return 'var(--mastery-40)';
  if (pct > 0) return 'var(--mastery-20)';
  return 'var(--mastery-0)';
}

function formatDuration(seconds?: number | null): string {
  if (!seconds || seconds <= 0) return '—';
  const m = Math.floor(seconds / 60);
  const s = seconds % 60;
  return m > 0 ? `${m}m ${s}s` : `${s}s`;
}

export const QuizHistory: React.FC = () => {
  const navigate = useNavigate();
  const [attempts, setAttempts] = useState<AttemptSummary[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState('');
  const [query, setQuery] = useState('');

  useEffect(() => {
    client
      .get('/analytics/student')
      .then((res) => {
        setAttempts(res.data.allAttempts || res.data.recentActivity || []);
      })
      .catch((err) => {
        console.error(err);
        setError('Failed to load quiz history.');
      })
      .finally(() => setLoading(false));
  }, []);

  const filtered = useMemo(() => {
    const q = query.trim().toLowerCase();
    if (!q) return attempts;
    return attempts.filter(
      (a) =>
        a.quizTitle.toLowerCase().includes(q) ||
        a.topicName.toLowerCase().includes(q) ||
        (a.chapterName || '').toLowerCase().includes(q)
    );
  }, [attempts, query]);

  if (loading) {
    return (
      <div className="container" style={{ padding: '40px 24px', color: 'var(--ink-muted)' }}>
        Loading quiz history…
      </div>
    );
  }

  return (
    <div className="container">
      <div className="page-header" style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'flex-end', flexWrap: 'wrap', gap: '12px' }}>
        <div>
          <h1>Quiz History</h1>
          <p style={{ color: 'var(--ink-muted)', marginTop: '4px' }}>
            All past quiz attempts — click any attempt to review your answers and AI tutor feedback.
          </p>
        </div>
        <input
          type="search"
          value={query}
          onChange={(e) => setQuery(e.target.value)}
          placeholder="Filter by quiz, topic, or chapter…"
          aria-label="Filter quiz history"
          style={{
            padding: '8px 12px',
            borderRadius: '8px',
            border: '1px solid var(--border)',
            background: 'var(--paper-2)',
            color: 'var(--ink)',
            minWidth: '240px',
            fontSize: '13px',
          }}
        />
      </div>

      {error && (
        <div className="card" style={{ color: 'var(--danger, #e5534b)', marginBottom: '16px' }}>
          {error}
        </div>
      )}

      {filtered.length === 0 ? (
        <div className="card" style={{ padding: '32px', textAlign: 'center', color: 'var(--ink-muted)' }}>
          {attempts.length === 0
            ? 'No completed quizzes yet. Start a module quiz to see your history here.'
            : 'No quiz attempts match your filter.'}
        </div>
      ) : (
        <div className="table-container">
          <table>
            <thead>
              <tr>
                <th>Quiz</th>
                <th>Topic</th>
                <th>Mode</th>
                <th>Score</th>
                <th>Accuracy</th>
                <th>Time</th>
                <th>Date</th>
                <th>AI Feedback</th>
              </tr>
            </thead>
            <tbody>
              {filtered.map((att) => (
                <tr
                  key={att.attemptId}
                  onClick={() => navigate(`/student/results/${att.attemptId}`)}
                  style={{ cursor: 'pointer' }}
                  className="clickable-row"
                >
                  <td style={{ fontWeight: 600, color: 'var(--ink)' }}>{att.quizTitle}</td>
                  <td style={{ color: 'var(--ink-muted)' }}>
                    {att.topicName}
                    {att.chapterName ? ` · ${att.chapterName}` : ''}
                  </td>
                  <td>
                    <span
                      style={{
                        fontSize: '11px',
                        fontWeight: 600,
                        padding: '2px 8px',
                        borderRadius: '12px',
                        background: att.adaptive ? 'var(--accent-light)' : 'var(--paper-3)',
                        color: att.adaptive ? 'var(--accent-dark)' : 'var(--ink-muted)',
                      }}
                    >
                      {att.adaptive ? 'Adaptive' : 'Fixed'}
                    </span>
                  </td>
                  <td>
                    <strong>{att.score}</strong> / {att.totalQuestions}
                  </td>
                  <td>
                    <span style={{ fontWeight: 700, fontSize: '12px', color: masteryColor(att.percentage) }}>
                      {att.percentage}%
                    </span>
                  </td>
                  <td style={{ color: 'var(--ink-muted)' }}>{formatDuration(att.timeSpent)}</td>
                  <td style={{ color: 'var(--ink-muted)' }}>{new Date(att.date).toLocaleDateString()}</td>
                  <td>
                    <span
                      style={{
                        fontSize: '12px',
                        fontWeight: 600,
                        color: att.hasAiFeedback ? 'var(--mastery-100)' : 'var(--accent)',
                      }}
                    >
                      {att.hasAiFeedback ? 'Saved · View →' : 'Open →'}
                    </span>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </div>
  );
};
