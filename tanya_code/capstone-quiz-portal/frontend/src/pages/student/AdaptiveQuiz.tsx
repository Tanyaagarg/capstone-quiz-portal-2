import React, { useEffect, useRef, useState } from 'react';
import { useNavigate } from 'react-router-dom';
import ReactMarkdown from 'react-markdown';
import client from '../../api/client';

/**
 * Adaptive quiz (computerised adaptive testing): one question at a time,
 * each chosen by the IRT engine from the student's answers so far.
 *
 * Each question shows its difficulty and whether it is harder or easier than
 * the previous one, so students can see the quiz adapting. No question
 * palette and no going back: the next question depends on the previous answer.
 */

export interface AdaptiveQuestion {
  id: string;
  text: string;
  optionA: string;
  optionB: string;
  optionC: string;
  optionD: string;
  imageUrl?: string | null;
  difficulty?: string;
}

export interface AdaptiveState {
  done: boolean;
  question: AdaptiveQuestion | null;
  answered: number;
  maxItems: number;
  minItems: number;
  startSource?: string;   // "topic_history" | "overall"
  historyUsed?: number;
}

const LEVEL: Record<string, number> = { EASY: 0, MEDIUM: 1, HARD: 2 };
const DIFF_STYLE: Record<string, { bg: string; fg: string; border: string }> = {
  EASY: { bg: 'rgba(5,150,105,0.08)', fg: '#047857', border: 'rgba(5,150,105,0.25)' },
  MEDIUM: { bg: 'rgba(245,158,11,0.10)', fg: '#b45309', border: 'rgba(245,158,11,0.3)' },
  HARD: { bg: 'rgba(220,38,38,0.08)', fg: '#b91c1c', border: 'rgba(220,38,38,0.25)' }
};

interface Props {
  attemptId: string;
  startedAt: string;
  initialState: AdaptiveState;
  quiz: { title: string; duration: number; topicId?: string };
}

export const AdaptiveQuiz: React.FC<Props> = ({ attemptId, startedAt, initialState, quiz }) => {
  const navigate = useNavigate();
  const [state, setState] = useState<AdaptiveState>(initialState);
  const [selected, setSelected] = useState<string | null>(null);
  const [changes, setChanges] = useState(0);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const [timeLeft, setTimeLeft] = useState(() =>
    Math.max(0, quiz.duration - Math.floor((Date.now() - new Date(startedAt).getTime()) / 1000))
  );
  const questionStart = useRef(Date.now());
  const submitted = useRef(false);
  // Direction the quiz moved after the last answer (by difficulty label).
  const [trend, setTrend] = useState<null | 'up' | 'down' | 'same'>(null);
  // Where the starting level came from (sent with the first question).
  const [startNote] = useState(() =>
    initialState.startSource === 'topic_history' && initialState.historyUsed
      ? `Your first question was chosen from your ${initialState.historyUsed} earlier answers on this topic.`
      : 'Your first question was chosen from your overall ability level.'
  );

  // AI hint drawer (same escalation as the fixed quiz)
  const [showHint, setShowHint] = useState(false);
  const [hintText, setHintText] = useState('');
  const [hintSources, setHintSources] = useState<any[]>([]);
  const [hintLoading, setHintLoading] = useState(false);
  const [hintLevel, setHintLevel] = useState(0);

  const finish = async () => {
    if (submitted.current) return;
    submitted.current = true;
    setBusy(true);
    try {
      const res = await client.post(`/attempts/${attemptId}/submit`, {});
      navigate(`/student/results/${attemptId}`, { state: { adaptiveUpdate: res.data.adaptiveUpdate || null } });
    } catch (e) {
      console.error(e);
      submitted.current = false;
      setBusy(false);
      setError('Could not submit the quiz. Please try again.');
    }
  };

  // Whole-quiz countdown
  useEffect(() => {
    const t = setInterval(() => {
      setTimeLeft(prev => {
        if (prev <= 1) {
          clearInterval(t);
          finish();
          return 0;
        }
        return prev - 1;
      });
    }, 1000);
    return () => clearInterval(t);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  // The engine decided the test is complete → submit.
  useEffect(() => {
    if (state.done) finish();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [state.done]);

  // New question → reset per-question state.
  useEffect(() => {
    setSelected(null);
    setChanges(0);
    setHintLevel(0);
    setShowHint(false);
    questionStart.current = Date.now();
  }, [state.question?.id]);

  const choose = (key: string) => {
    if (selected && selected !== key) setChanges(c => c + 1);
    setSelected(key);
  };

  const next = async () => {
    if (!state.question || !selected || busy) return;
    setBusy(true);
    setError('');
    try {
      const res = await client.post(`/attempts/${attemptId}/answer`, {
        questionId: state.question.id,
        selectedAnswer: selected,
        timeSpent: Math.round((Date.now() - questionStart.current) / 1000),
        answerChanges: changes
      });
      const prev = state.question.difficulty;
      const nextQ: AdaptiveQuestion | null = res.data.question;
      if (prev && nextQ?.difficulty && prev in LEVEL && nextQ.difficulty in LEVEL) {
        const d = LEVEL[nextQ.difficulty] - LEVEL[prev];
        setTrend(d > 0 ? 'up' : d < 0 ? 'down' : 'same');
      }
      setState(res.data);
    } catch (e: any) {
      const resync = e?.response?.status === 409 ? e.response.data?.state : null;
      if (resync) setState(resync);
      else setError(e?.response?.data?.error || 'Could not save your answer. Please try again.');
    } finally {
      setBusy(false);
    }
  };

  const askHint = async () => {
    if (!state.question) return;
    const level = Math.min(3, hintLevel + 1);
    setHintLevel(level);
    setShowHint(true);
    setHintLoading(true);
    try {
      const res = await client.post('/ai/ask', {
        message: level === 1
          ? `I need a hint for this question: ${state.question.text}`
          : `I'm still stuck on this question, can I have another hint? ${state.question.text}`,
        mode: 'hint',
        hintLevel: level,
        questionId: state.question.id,
        topicId: quiz.topicId,
        questionText: state.question.text
      });
      setHintText(res.data.aiMessage.message);
      setHintSources(res.data.sources || []);
    } catch {
      setHintText('Think about which law or formula this question is testing, and what changes and what stays the same.');
      setHintSources([]);
    } finally {
      setHintLoading(false);
    }
  };

  const fmt = (s: number) => `${Math.floor(s / 60).toString().padStart(2, '0')}:${(s % 60).toString().padStart(2, '0')}`;
  const q = state.question;
  const position = state.answered + 1;
  const canFinishEarly = state.answered >= state.minItems;

  if (!q) {
    return <div className="loading animate-fade-in">Calculating your result…</div>;
  }

  return (
    <div className="animate-fade-in" style={{ background: 'var(--color-bg)', minHeight: '100vh', color: 'var(--color-text)', fontFamily: 'var(--font-sans)', display: 'flex', flexDirection: 'column' }}>
      <header style={{ background: 'var(--color-surface)', borderBottom: '1px solid var(--color-border)', padding: '12px 24px', display: 'flex', justifyContent: 'space-between', alignItems: 'center', boxShadow: 'var(--shadow-sm)' }}>
        <div>
          <span style={{ fontSize: '11px', fontWeight: 700, padding: '2px 10px', borderRadius: '20px', background: 'rgba(79,70,229,0.10)', color: '#4338ca', border: '1px solid rgba(79,70,229,0.3)', letterSpacing: '0.4px' }}>
            ⚡ ADAPTIVE QUIZ
          </span>
          <h2 style={{ fontSize: '18px', fontWeight: 700, margin: '2px 0 0 0', color: 'var(--color-text-dark)' }}>{quiz.title}</h2>
        </div>
        <div style={{ display: 'flex', alignItems: 'center', gap: '20px' }}>
          <div style={{ background: 'var(--color-accent-light)', border: '1px solid var(--color-accent)', borderRadius: '12px', padding: '6px 16px' }}>
            <div style={{ fontSize: '10px', color: 'var(--color-text-light)', fontWeight: 700 }}>TIME REMAINING</div>
            <div style={{ fontSize: '18px', fontWeight: 700, color: 'var(--color-accent-dark)' }}>{fmt(timeLeft)}</div>
          </div>
          <button onClick={askHint} className="btn btn-primary" style={{ fontSize: '13px' }} disabled={busy}>
            🤖 {hintLevel === 0 ? 'AI Hint' : hintLevel < 3 ? 'Another Hint' : 'Show Hint Again'}
          </button>
        </div>
      </header>

      <div style={{ flex: 1, padding: '32px', maxWidth: '860px', width: '100%', margin: '0 auto' }}>
        <div style={{ marginBottom: '8px', display: 'flex', justifyContent: 'space-between', alignItems: 'center' }}>
          <span style={{ fontSize: '18px', fontWeight: 700, color: 'var(--color-accent-dark)' }}>
            Question {position} <span style={{ fontWeight: 500, color: 'var(--color-text-light)', fontSize: '14px' }}>of up to {state.maxItems}</span>
          </span>
          <div style={{ display: 'flex', alignItems: 'center', gap: '10px' }}>
            {trend && (
              <span style={{ fontSize: '12px', fontWeight: 600, color: 'var(--color-text-light)' }}>
                {trend === 'up' ? '↑ Harder than the last question'
                  : trend === 'down' ? '↓ Easier than the last question'
                  : '→ Same level as the last question'}
              </span>
            )}
            {q.difficulty && DIFF_STYLE[q.difficulty] && (
              <span style={{
                fontSize: '11px', fontWeight: 700, padding: '4px 12px', borderRadius: '20px', letterSpacing: '0.03em',
                background: DIFF_STYLE[q.difficulty].bg, color: DIFF_STYLE[q.difficulty].fg, border: `1px solid ${DIFF_STYLE[q.difficulty].border}`
              }}>
                Difficulty: {q.difficulty}
              </span>
            )}
          </div>
        </div>
        <div style={{ height: '6px', background: 'var(--color-border)', borderRadius: '3px', marginBottom: '12px' }}>
          <div style={{ height: '100%', width: `${Math.min(100, (state.answered / state.maxItems) * 100)}%`, background: 'var(--color-accent)', borderRadius: '3px', transition: 'width 0.3s ease' }} />
        </div>
        <p style={{ fontSize: '12.5px', color: 'var(--color-text-light)', margin: '0 0 24px 0' }}>
          Each question is picked for you from your answers so far and your mastery of this topic, so answers can't be
          changed once you move on. {position === 1 ? startNote : ''}
        </p>

        <div style={{ fontSize: '18px', fontWeight: 600, color: 'var(--color-text-dark)', lineHeight: 1.6, marginBottom: '28px' }}>{q.text}</div>

        {q.imageUrl && (
          <div style={{ marginBottom: '28px', textAlign: 'center' }}>
            <img src={q.imageUrl} alt="Question diagram" style={{ maxWidth: '100%', maxHeight: '240px', borderRadius: '16px', border: '1px solid var(--color-border)' }} />
          </div>
        )}

        <div style={{ display: 'flex', flexDirection: 'column', gap: '14px', marginBottom: '32px' }}>
          {([['A', q.optionA], ['B', q.optionB], ['C', q.optionC], ['D', q.optionD]] as const).map(([key, text]) => {
            const isSel = selected === key;
            return (
              <div
                key={key}
                onClick={() => !busy && choose(key)}
                style={{
                  padding: '16px 20px', borderRadius: '16px', cursor: busy ? 'default' : 'pointer',
                  background: isSel ? 'var(--color-accent-light)' : 'var(--color-surface)',
                  border: isSel ? '2px solid var(--color-accent)' : '1px solid var(--color-border)',
                  color: isSel ? 'var(--color-accent-dark)' : 'var(--color-text)',
                  display: 'flex', alignItems: 'center', gap: '16px', transition: 'all 0.2s ease'
                }}
              >
                <div style={{
                  width: '32px', height: '32px', borderRadius: '50%', display: 'flex', alignItems: 'center', justifyContent: 'center', fontWeight: 700, fontSize: '14px',
                  background: isSel ? 'var(--color-accent)' : 'var(--color-bg)', color: isSel ? 'var(--color-text-inverse)' : 'var(--color-text-light)',
                  border: isSel ? 'none' : '1px solid var(--color-border)'
                }}>{key}</div>
                <div style={{ fontSize: '15.5px', fontWeight: 600 }}>{text}</div>
              </div>
            );
          })}
        </div>

        {error && <div className="alert alert-danger" style={{ marginBottom: '16px' }}>{error}</div>}

        <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', paddingTop: '20px', borderTop: '1px solid var(--color-border)' }}>
          <button
            onClick={() => window.confirm('Finish the quiz now? Your result will be based on the questions answered so far.') && finish()}
            className="btn btn-outline" style={{ fontSize: '14px' }} disabled={busy || !canFinishEarly}
            title={canFinishEarly ? '' : `Answer at least ${state.minItems} questions to finish early`}
          >
            Finish now
          </button>
          <button onClick={next} className="btn btn-primary" style={{ fontSize: '14px', padding: '12px 28px' }} disabled={!selected || busy}>
            {busy ? 'Saving…' : 'Submit answer ➔'}
          </button>
        </div>
      </div>

      {showHint && (
        <div style={{ position: 'fixed', top: 0, right: 0, width: '440px', height: '100vh', background: 'var(--glass-bg)', backdropFilter: 'blur(24px)', borderLeft: '2px solid var(--color-primary)', padding: '32px', zIndex: 1000, overflowY: 'auto', boxShadow: '-10px 0 30px rgba(79, 70, 229, 0.15)' }} className="animate-fade-in">
          <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', marginBottom: '24px' }}>
            <h3 style={{ fontSize: '18px', color: 'var(--color-primary-dark)', margin: 0, fontWeight: 700 }}>🤖 AI Tutor — hint {hintLevel} of 3</h3>
            <button onClick={() => setShowHint(false)} className="btn btn-outline" style={{ padding: '6px 12px' }}>✕</button>
          </div>
          {hintLoading ? (
            <div className="loading" style={{ padding: '60px 0', textAlign: 'center' }}>Looking through your study material…</div>
          ) : (
            <>
              <div style={{ background: 'var(--color-primary-light)', border: '1px solid var(--color-primary)', borderRadius: '16px', padding: '20px', fontSize: '14.5px', lineHeight: 1.6, marginBottom: '24px' }}>
                <ReactMarkdown>{hintText}</ReactMarkdown>
              </div>
              {hintSources.map((src, i) => (
                <div key={i} style={{ background: 'var(--color-surface)', borderRadius: '12px', padding: '14px 16px', fontSize: '13px', marginBottom: '12px', borderLeft: '4px solid var(--color-accent)' }}>
                  <div style={{ fontWeight: 700, color: 'var(--color-accent-dark)' }}>{src.ref ? `${src.ref} ` : ''}{src.title}</div>
                  <div style={{ fontStyle: 'italic', margin: '6px 0', lineHeight: 1.5 }}>"{src.excerpt}"</div>
                  {src.page && <div style={{ fontSize: '11px', color: 'var(--color-text-light)', fontWeight: 600 }}>{src.page}</div>}
                </div>
              ))}
            </>
          )}
        </div>
      )}
    </div>
  );
};
