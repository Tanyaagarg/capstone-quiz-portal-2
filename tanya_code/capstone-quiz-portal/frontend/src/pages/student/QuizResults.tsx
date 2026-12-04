import React, { useEffect, useState } from 'react';
import { ArrowRight, Bot, Brain, Check, ClipboardList, Pin, TrendingDown, TrendingUp } from 'lucide-react';
import { useParams, Link, useLocation } from 'react-router-dom';
import client, { SERVER_ORIGIN } from '../../api/client';
import ReactMarkdown from 'react-markdown';

interface ResponseItem {
  id: string;
  selectedAnswer: 'A' | 'B' | 'C' | 'D' | null;
  timeSpent: number;
  answerChanges: number;
  question: {
    id: string;
    text: string;
    optionA: string;
    optionB: string;
    optionC: string;
    optionD: string;
    correctAnswer: 'A' | 'B' | 'C' | 'D';
    imageUrl?: string;
    difficulty?: string;
  };
}

interface AttemptResult {
  id: string;
  score: number;
  timeSpent: number;
  adaptive?: boolean;
  quiz: {
    title: string;
    questions: { id: string }[];
  };
  responses: ResponseItem[];
  studentStanding?: {
    theta: number;
    xp: number;
    masteryProbability: number;
    prerequisiteGaps: { id: string; name: string; chapterName: string }[];
  };
}

// ── Study recommendations (computed by the backend for wrong answers) ──────
interface StudySource { ref?: string; title: string; excerpt?: string; page?: string }
interface StudyLinkItem {
  kind: 'prerequisite' | 'notes' | 'practice' | 'video' | 'article' | 'video-search';
  title: string;
  reason: string;
  to?: string;   // in-app route
  href?: string; // external address
}
interface QuestionRec {
  concepts: { code: string; name: string; ncertSection?: string | null; formula?: string | null; misconception?: string | null }[];
  links: StudyLinkItem[];
}
interface StudyPlanStep { text: string; to?: string; href?: string }
interface EvaluationPayload {
  evaluations: Record<string, string>;
  sources?: Record<string, StudySource[]>;
  recommendations?: Record<string, QuestionRec>;
  studyPlan?: StudyPlanStep[];
}

const LINK_LABEL: Record<StudyLinkItem['kind'], string> = {
  prerequisite: 'Revise first',
  notes: 'Study notes',
  practice: 'Practice',
  video: 'Video',
  article: 'Article',
  'video-search': 'Video search'
};

const StudyLinkRow: React.FC<{ link: StudyLinkItem }> = ({ link }) => {
  const body = (
    <>
      <span style={{ fontSize: '10px', fontWeight: 700, textTransform: 'uppercase', letterSpacing: '0.04em', color: 'var(--color-primary-dark)', minWidth: '78px' }}>
        {LINK_LABEL[link.kind]}
      </span>
      <span style={{ flex: 1 }}>
        <span style={{ display: 'block', fontSize: '13px', fontWeight: 600, color: 'var(--color-text-dark)' }}>
          {link.title}{link.href ? ' ↗' : ''}
        </span>
        <span style={{ display: 'block', fontSize: '12px', color: 'var(--color-text-light)', marginTop: '2px' }}>{link.reason}</span>
      </span>
      <ArrowRight size={14} />
    </>
  );
  const style: React.CSSProperties = {
    display: 'flex', alignItems: 'center', gap: '10px', padding: '8px 12px', textDecoration: 'none',
    background: 'var(--color-surface)', border: '1px solid var(--color-border)', borderRadius: 'var(--radius-md)', color: 'inherit'
  };
  return link.href
    ? <a href={link.href} target="_blank" rel="noopener noreferrer" style={style}>{body}</a>
    : <Link to={link.to || '#'} style={style}>{body}</Link>;
};

interface AdaptiveUpdate {
  thetaBefore: number;
  thetaAfter: number;
  thetaDelta: number;
  masteryProbability: number;
  prerequisiteGaps: string[];
  possibleGaps?: string[];
  untestableDomains?: string[];
  domainZScores?: Record<string, number>;
  gapSummary?: string;
}

export const QuizResults: React.FC = () => {
  const { attemptId } = useParams();
  const location = useLocation();
  // adaptiveUpdate is passed via navigation state from TakeQuiz after submit
  const adaptiveUpdate: AdaptiveUpdate | null = (location.state as any)?.adaptiveUpdate || null;

  const [result, setResult] = useState<AttemptResult | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState('');
  const [evalData, setEvalData] = useState<EvaluationPayload | null>(null);
  const evaluations = evalData?.evaluations ?? null;
  const [evalLoading, setEvalLoading] = useState(false);

  useEffect(() => {
    const fetchResults = async () => {
      try {
        const res = await client.get(`/attempts/${attemptId}/results`);
        setResult(res.data);
      } catch (err) {
        console.error(err);
        setError('Failed to retrieve quiz grading results.');
      } finally {
        setLoading(false);
      }
    };
    fetchResults();
  }, [attemptId]);

  useEffect(() => {
    if (result && !evalData && !evalLoading) {
      setEvalLoading(true);
      client.get(`/attempts/${attemptId}/evaluations`)
        .then(res => setEvalData(res.data))
        .catch(err => console.error("Failed to load evaluations", err))
        .finally(() => setEvalLoading(false));
    }
  }, [result, attemptId, evalData, evalLoading]);

  if (loading) {
    return <div style={{ fontWeight: 600, padding: '40px', color: 'var(--color-text-light)' }}>Grading your answers...</div>;
  }

  if (error || !result) {
    return <div className="alert alert-danger" style={{ margin: '40px' }}>{error || 'Results not found.'}</div>;
  }

  const totalQuestions = result.quiz.questions.length;
  const scorePercent = Math.round((result.score / totalQuestions) * 100);
  // Adaptive attempts: score is the IRT estimate of correct answers on the
  // whole quiz; the student answered only some of its questions.
  const asked = result.responses.filter(r => r.selectedAnswer !== null);
  const askedCorrect = asked.filter(r => r.selectedAnswer === r.question.correctAnswer).length;
  const displayScore = result.adaptive ? (Math.round(result.score * 10) / 10).toString() : String(result.score);
  const questionsSeen = result.adaptive ? (asked.length || 1) : (totalQuestions || 1);

  const formatTime = (sec: number) => {
    const mins = Math.floor(sec / 60);
    const secs = sec % 60;
    return mins > 0 ? `${mins}m ${secs}s` : `${secs}s`;
  };

  const totalAnswerChanges = result.responses.reduce((sum, r) => sum + r.answerChanges, 0);

  // IRT Tier label helpers
  const getThetaTier = (theta: number): { tier: string; color: string } => {
    if (theta >= 1.5) return { tier: 'Expert', color: '#047857' };
    if (theta >= 0.8) return { tier: 'Advanced', color: '#065f46' };
    if (theta >= 0.0) return { tier: 'Proficient', color: '#1d4ed8' };
    if (theta >= -0.8) return { tier: 'Developing', color: '#b45309' };
    return { tier: 'Beginning', color: '#b91c1c' };
  };

  return (
    <div className="page page-narrow animate-fade-in">
      <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', marginBottom: '24px' }}>
        <div>
          <span style={{ fontSize: '11px', fontWeight: 700, color: 'var(--color-text-light)', textTransform: 'uppercase', letterSpacing: '0.5px' }}>
            Results Summary
          </span>
          {result.adaptive && (
            <span style={{ marginLeft: '10px', fontSize: '11px', fontWeight: 700, padding: '2px 8px', borderRadius: '20px', background: 'rgba(79,70,229,0.10)', color: '#4338ca', border: '1px solid rgba(79,70,229,0.3)' }}>
              ⚡ Adaptive quiz
            </span>
          )}
          <h1 className="header-title" style={{ fontSize: '24px', marginTop: '4px' }}>{result.quiz.title}</h1>
        </div>
        <Link to="/student/dashboard" className="btn btn-accent" style={{ padding: '8px 16px', fontSize: '13px' }}>
          Back to Dashboard
        </Link>
      </div>

      <div className="card" style={{ display: 'grid', gridTemplateColumns: '1fr 1fr', gap: '32px', padding: '32px', marginBottom: '32px' }}>
        {/* Left Side Score Indicator */}
        <div style={{ display: 'flex', flexDirection: 'column', alignItems: 'center', justifyContent: 'center', borderRight: '1px solid var(--color-border)', paddingRight: '16px' }}>
          <div style={{
            width: '120px',
            height: '120px',
            borderRadius: '50%',
            border: '6px solid var(--color-primary)',
            display: 'flex',
            alignItems: 'center',
            justifyContent: 'center',
            flexDirection: 'column',
            marginBottom: '16px'
          }}>
            <span style={{ fontSize: '28px', fontWeight: 700, color: 'var(--color-text-dark)' }}>{displayScore}</span>
            <span style={{ fontSize: '13px', fontWeight: 600, color: 'var(--color-text-light)' }}>out of {totalQuestions}</span>
          </div>

          <h2 style={{ fontSize: '18px', fontWeight: 700, color: 'var(--color-primary-dark)', margin: 0 }}>
            {result.adaptive ? `${scorePercent}% estimated score` : `${scorePercent}% Accuracy`}
          </h2>
          {result.adaptive && (
            <p style={{ fontSize: '12px', color: 'var(--color-text-light)', marginTop: '6px', textAlign: 'center', maxWidth: '260px' }}>
              Adaptive quiz: you answered {asked.length} questions chosen for your level ({askedCorrect} correct). The score
              estimates how many of all {totalQuestions} questions you would get right.
            </p>
          )}
          <p style={{ fontSize: '12.5px', color: 'var(--color-text-light)', marginTop: '6px' }}>
            {scorePercent >= 75 ? 'Excellent understanding!' : scorePercent >= 40 ? 'Good effort, keep practicing!' : 'Needs immediate concept review.'}
          </p>
        </div>

        {/* Right Side Stats Details */}
        <div style={{ display: 'flex', flexDirection: 'column', justifyContent: 'center', gap: '16px' }}>
          <div style={{ display: 'flex', justifyContent: 'space-between', fontSize: '14px' }}>
            <span style={{ fontWeight: 600, color: 'var(--color-text-light)' }}>Time Spent:</span>
            <span style={{ fontWeight: 700, color: 'var(--color-text-dark)' }}>{formatTime(result.timeSpent)}</span>
          </div>

          <div style={{ display: 'flex', justifyContent: 'space-between', fontSize: '14px' }}>
            <span style={{ fontWeight: 600, color: 'var(--color-text-light)' }}>Average Time per Q:</span>
            <span style={{ fontWeight: 700, color: 'var(--color-text-dark)' }}>
              {Math.round(result.timeSpent / questionsSeen)}s
            </span>
          </div>

          <div style={{ display: 'flex', justifyContent: 'space-between', fontSize: '14px' }}>
            <span style={{ fontWeight: 600, color: 'var(--color-text-light)' }}>Answer Modifications:</span>
            <span style={{ fontWeight: 700, color: 'var(--color-text-dark)' }}>{totalAnswerChanges} times</span>
          </div>
        </div>
      </div>

      {/* IRT Ability Update Banner — rendered when coming from quiz submit with theta data */}
      {adaptiveUpdate && (
        <div style={{
          marginBottom: '28px',
          borderRadius: '16px',
          padding: '20px 28px',
          background: adaptiveUpdate.thetaDelta >= 0
            ? 'linear-gradient(135deg, rgba(5,150,105,0.08) 0%, rgba(16,185,129,0.04) 100%)'
            : 'linear-gradient(135deg, rgba(220,38,38,0.07) 0%, rgba(252,165,165,0.03) 100%)',
          border: `1px solid ${adaptiveUpdate.thetaDelta >= 0 ? 'rgba(5,150,105,0.25)' : 'rgba(220,38,38,0.2)'}`,
          display: 'flex',
          alignItems: 'center',
          gap: '20px',
          flexWrap: 'wrap'
        }}>
          <div>{adaptiveUpdate.thetaDelta >= 0 ? <TrendingUp size={32} color="#047857" /> : <TrendingDown size={32} color="#b91c1c" />}</div>
          <div style={{ flex: 1 }}>
            <div style={{ fontSize: '12px', fontWeight: 700, textTransform: 'uppercase', letterSpacing: '0.08em', color: 'var(--color-text-light)', marginBottom: '4px' }}>
              IRT Ability Score Updated
            </div>
            <div style={{ display: 'flex', alignItems: 'center', gap: '12px', flexWrap: 'wrap' }}>
              <span style={{ fontSize: '20px', fontWeight: 700, color: 'var(--color-text-dark)' }}>
                θ {adaptiveUpdate.thetaBefore >= 0 ? '+' : ''}{adaptiveUpdate.thetaBefore.toFixed(2)}
              </span>
              <ArrowRight size={20} color="var(--color-text-light)" />
              <span style={{
                fontSize: '22px', fontWeight: 700,
                color: adaptiveUpdate.thetaDelta >= 0 ? '#047857' : '#b91c1c'
              }}>
                θ {adaptiveUpdate.thetaAfter >= 0 ? '+' : ''}{adaptiveUpdate.thetaAfter.toFixed(2)}
                <span style={{ fontSize: '13px', fontWeight: 600, marginLeft: '8px' }}>
                  ({adaptiveUpdate.thetaDelta >= 0 ? '+' : ''}{adaptiveUpdate.thetaDelta.toFixed(2)})
                </span>
              </span>
              {(() => {
                const { tier, color } = getThetaTier(adaptiveUpdate.thetaAfter);
                return (
                  <span style={{
                    fontSize: '12px', fontWeight: 700, padding: '4px 14px', borderRadius: '20px',
                    background: `${color}18`, color, border: `1px solid ${color}40`
                  }}>
                    {tier} Level
                  </span>
                );
              })()}
            </div>
          </div>
          <div style={{ textAlign: 'right' }}>
            <div style={{ fontSize: '11px', fontWeight: 700, color: 'var(--color-text-light)', textTransform: 'uppercase', marginBottom: '4px' }}>Mastery</div>
            <div style={{ fontSize: '20px', fontWeight: 800, color: adaptiveUpdate.masteryProbability >= 0.7 ? '#047857' : adaptiveUpdate.masteryProbability >= 0.5 ? '#b45309' : '#b91c1c' }}>
              {Math.round(adaptiveUpdate.masteryProbability * 100)}%
            </div>
          </div>
          {adaptiveUpdate.gapSummary && (
            <div style={{ flexBasis: '100%', paddingTop: '10px', borderTop: '1px solid rgba(0,0,0,0.08)', fontSize: '13px', color: 'var(--color-text-dark)' }}>
              <strong>Domain Gap Summary:</strong> {adaptiveUpdate.gapSummary}
            </div>
          )}
        </div>
      )}

      {result.studentStanding && (
        <div className="card" style={{ padding: '24px', marginBottom: '32px', backgroundColor: 'var(--color-surface)', borderLeft: '3px solid var(--color-primary)' }}>
          <h2 style={{ fontSize: '18px', fontWeight: 700, color: 'var(--color-text-dark)', marginBottom: '16px', display: 'flex', alignItems: 'center', gap: '8px' }}>
            <Brain size={20} /> Concept Mastery & Growth
          </h2>
          
          <div style={{ display: 'grid', gridTemplateColumns: '1fr 1fr', gap: '24px' }}>
            <div>
              <div style={{ marginBottom: '16px' }}>
                <div style={{ display: 'flex', justifyContent: 'space-between', marginBottom: '4px', fontSize: '13px' }}>
                  <span style={{ fontWeight: 600, color: 'var(--color-text-light)' }}>BKT Mastery Probability</span>
                  <span style={{ fontWeight: 700, color: 'var(--color-text-dark)' }}>{Math.round(result.studentStanding.masteryProbability * 100)}%</span>
                </div>
                <div style={{ width: '100%', height: '8px', backgroundColor: 'var(--color-bg)', borderRadius: '4px', overflow: 'hidden' }}>
                  <div style={{ width: `${Math.round(result.studentStanding.masteryProbability * 100)}%`, height: '100%', backgroundColor: result.studentStanding.masteryProbability >= 0.8 ? 'var(--color-success)' : result.studentStanding.masteryProbability >= 0.5 ? 'var(--color-warning)' : 'var(--color-danger)' }} />
                </div>
              </div>
              
              <div>
                <div style={{ display: 'flex', justifyContent: 'space-between', marginBottom: '4px', fontSize: '13px' }}>
                  <span style={{ fontWeight: 600, color: 'var(--color-text-light)' }}>IRT Ability (θ)</span>
                  <span style={{ fontWeight: 700, color: 'var(--color-text-dark)' }}>{result.studentStanding.theta > 0 ? '+' : ''}{result.studentStanding.theta.toFixed(2)}</span>
                </div>
                <div style={{ fontSize: '12px', color: 'var(--color-text-light)' }}>
                  {result.studentStanding.theta >= 1.0 ? 'Advanced Level' : result.studentStanding.theta >= 0.0 ? 'Intermediate Level' : 'Beginner Level'}
                </div>
              </div>
            </div>

            <div style={{ paddingLeft: '24px', borderLeft: '1px solid var(--color-border)' }}>
              <h3 style={{ fontSize: '14px', fontWeight: 700, color: 'var(--color-text-dark)', marginBottom: '12px' }}>Knowledge Graph Tracing</h3>
              {result.studentStanding.prerequisiteGaps && result.studentStanding.prerequisiteGaps.length > 0 ? (
                <div>
                  <p style={{ fontSize: '13px', color: 'var(--color-text-light)', marginBottom: '12px' }}>Based on your performance, you may want to review these foundational concepts first:</p>
                  <ul style={{ paddingLeft: '20px', margin: 0, fontSize: '13.5px', fontWeight: 500 }}>
                    {result.studentStanding.prerequisiteGaps.map(gap => (
                      <li key={gap.id} style={{ color: 'var(--color-primary-dark)', marginBottom: '6px' }}>
                        {gap.name} <span style={{ color: 'var(--color-text-light)', fontSize: '12px', fontWeight: 400 }}>({gap.chapterName})</span>
                      </li>
                    ))}
                  </ul>
                </div>
              ) : (
                <div style={{ display: 'flex', alignItems: 'center', gap: '8px', color: 'var(--color-success-dark)', fontSize: '13px', fontWeight: 500, backgroundColor: 'var(--color-success-bg)', padding: '12px', borderRadius: 'var(--radius-sm)' }}>
                  <Check size={16} /> You have a solid foundation for this topic. No prerequisite gaps detected!
                </div>
              )}
            </div>
          </div>
        </div>
      )}

      {evalData?.studyPlan && evalData.studyPlan.length > 0 && (
        <div className="card" style={{ marginBottom: '28px', padding: '20px 24px', borderLeft: '6px solid var(--color-primary)' }}>
          <h3 style={{ margin: '0 0 4px', fontSize: '16px', fontWeight: 700, color: 'var(--color-text-dark)', display: 'flex', alignItems: 'center', gap: '8px' }}>
            <ClipboardList size={18} /> Your study plan
          </h3>
          <p style={{ margin: '0 0 12px', fontSize: '12.5px', color: 'var(--color-text-light)' }}>
            Based on the questions you missed, in the order that will help most.
          </p>
          <ol style={{ margin: 0, paddingLeft: '20px', display: 'flex', flexDirection: 'column', gap: '8px', fontSize: '13.5px' }}>
            {evalData.studyPlan.map((step, i) => (
              <li key={i}>
                {step.href
                  ? <a href={step.href} target="_blank" rel="noopener noreferrer" style={{ color: 'var(--color-primary-dark)', fontWeight: 600 }}>{step.text} ↗</a>
                  : step.to
                    ? <Link to={step.to} style={{ color: 'var(--color-primary-dark)', fontWeight: 600 }}>{step.text}</Link>
                    : step.text}
              </li>
            ))}
          </ol>
        </div>
      )}

      <h2 style={{ fontSize: '18px', fontWeight: 700, color: 'var(--color-text-dark)', marginBottom: '20px' }}>
        Question-by-Question Analysis
      </h2>

      <div style={{ display: 'flex', flexDirection: 'column', gap: '24px' }}>
        {result.responses.map((resp, idx) => {
          const isCorrect = resp.selectedAnswer === resp.question.correctAnswer;
          
          return (
            <div key={resp.id} className="card" style={{ borderLeft: `6px solid ${isCorrect ? 'var(--color-success)' : 'var(--color-danger)'}` }}>
              <div style={{ display: 'flex', justifyContent: 'space-between', marginBottom: '14px', fontSize: '13px' }}>
                <span style={{ fontWeight: 700, color: 'var(--color-text-dark)', display: 'flex', alignItems: 'center', gap: '8px' }}>
                  Question {idx + 1}
                  {result.adaptive && resp.question.difficulty && (
                    <span className={`badge badge-${resp.question.difficulty.toLowerCase()}`} style={{ fontSize: '10.5px' }}>
                      {resp.question.difficulty}
                    </span>
                  )}
                </span>
                <span className={`badge ${isCorrect ? 'badge-easy' : 'badge-hard'}`}>
                  {isCorrect ? 'Correct' : 'Incorrect'}
                </span>
              </div>

              {resp.question.imageUrl && (
                <div style={{ display: 'flex', justifyContent: 'center', marginBottom: '16px' }}>
                  <img
                    src={`${SERVER_ORIGIN}${resp.question.imageUrl}`}
                    alt="Question Diagram"
                    style={{
                      maxWidth: '100%',
                      maxHeight: '200px',
                      borderRadius: 'var(--radius-md)',
                      border: '1px solid var(--color-border)'
                    }}
                  />
                </div>
              )}

              <p style={{ fontSize: '14.5px', fontWeight: 600, color: 'var(--color-text-dark)', marginBottom: '16px' }}>
                {resp.question.text}
              </p>

              <div style={{ display: 'grid', gridTemplateColumns: '1fr 1fr', gap: '12px', marginBottom: '16px' }}>
                {['A', 'B', 'C', 'D'].map((opt) => {
                  const textKey = `option${opt}` as keyof typeof resp.question;
                  const isUserSel = resp.selectedAnswer === opt;
                  const isCorrectSel = resp.question.correctAnswer === opt;

                  let border = '1px solid var(--color-border)';
                  let background = 'var(--color-surface)';
                  let color = 'var(--color-text)';

                  if (isCorrectSel) {
                    border = '2px solid var(--color-success)';
                    background = 'var(--color-success-bg)';
                    color = 'var(--color-success-text)';
                  } else if (isUserSel && !isCorrect) {
                    border = '2px solid var(--color-danger)';
                    background = 'var(--color-danger-bg)';
                    color = 'var(--color-danger-text)';
                  }

                  return (
                    <div
                      key={opt}
                      style={{
                        padding: '10px 14px',
                        borderRadius: 'var(--radius-md)',
                        border,
                        backgroundColor: background,
                        color,
                        fontSize: '13.5px',
                        fontWeight: 500,
                        display: 'flex',
                        alignItems: 'center'
                      }}
                    >
                      <span style={{
                        width: '20px',
                        height: '20px',
                        borderRadius: '50%',
                        display: 'inline-flex',
                        alignItems: 'center',
                        justifyContent: 'center',
                        marginRight: '8px',
                        backgroundColor: isCorrectSel ? 'var(--color-success)' : isUserSel ? 'var(--color-danger)' : 'var(--color-bg)',
                        color: isCorrectSel || isUserSel ? 'white' : 'var(--color-text)',
                        fontSize: '11px',
                        fontWeight: 700
                      }}>
                        {opt}
                      </span>
                      {resp.question[textKey]}
                    </div>
                  );
                })}
              </div>

              <div style={{ display: 'flex', gap: '16px', fontSize: '12px', color: 'var(--color-text-light)', fontWeight: 600, borderTop: '1px solid var(--color-border)', paddingTop: '10px' }}>
                <span>Time Spent: {resp.timeSpent}s</span>
                <span>Answer Modifications: {resp.answerChanges} times</span>
              </div>

              {/* Detailed Evaluation Section */}
              <div style={{ marginTop: '16px', background: 'var(--color-primary-light)', padding: '16px', borderRadius: 'var(--radius-md)', border: '1px solid var(--color-primary)', display: 'flex', gap: '12px', alignItems: 'flex-start' }}>
                <Bot size={22} />
                <div style={{ width: '100%' }}>
                  <div style={{ display: 'flex', alignItems: 'center', gap: '10px', marginBottom: '8px', flexWrap: 'wrap' }}>
                    <h4 style={{ margin: 0, fontSize: '13px', color: 'var(--color-primary-dark)', fontWeight: 700 }}>Personalized AI Evaluation</h4>
                    {adaptiveUpdate && (() => {
                      const { tier, color } = getThetaTier(adaptiveUpdate.thetaAfter);
                      return (
                        <span style={{
                          fontSize: '10px', fontWeight: 700, padding: '2px 10px', borderRadius: '20px',
                          background: `${color}18`, color, border: `1px solid ${color}40`,
                          letterSpacing: '0.04em'
                        }}>
                          {tier} Level Response
                        </span>
                      );
                    })()}
                  </div>
                  <div style={{ margin: 0, fontSize: '14px', color: 'var(--color-text-dark)', lineHeight: 1.5, display: 'block' }}>
                    {evaluations ? (
                      evaluations[resp.question.id] ? (
                        <ReactMarkdown>{evaluations[resp.question.id]}</ReactMarkdown>
                      ) : (
                        'No detailed evaluation available.'
                      )
                    ) : (
                      <span style={{ fontStyle: 'italic', color: 'var(--color-text-light)' }}>Generating personalized evaluation...</span>
                    )}
                  </div>
                  {evaluations && evaluations[resp.question.id] && !isCorrect && (() => {
                    const refs = evalData?.sources?.[resp.question.id] ?? [];
                    const rec = evalData?.recommendations?.[resp.question.id];
                    return (
                      <>
                        {refs.length > 0 && (
                          <details style={{ marginTop: '10px', padding: '8px 12px', borderRadius: '8px', background: 'rgba(79,70,229,0.05)', borderLeft: '3px solid var(--color-primary)', fontSize: '12px', color: 'var(--color-text-light)' }}>
                            <summary style={{ cursor: 'pointer', fontWeight: 700, color: 'var(--color-primary-dark)' }}>
                              NCERT-grounded — {refs.length} reference{refs.length === 1 ? '' : 's'} used
                            </summary>
                            <ul style={{ margin: '8px 0 0', paddingLeft: '18px', display: 'flex', flexDirection: 'column', gap: '6px' }}>
                              {refs.map((r, i) => (
                                <li key={i}>
                                  <span style={{ fontWeight: 600, color: 'var(--color-text-dark)' }}>{r.ref} {r.title}{r.page ? ` · ${r.page}` : ''}</span>
                                  {r.excerpt && <div style={{ marginTop: '2px' }}>{r.excerpt}</div>}
                                </li>
                              ))}
                            </ul>
                          </details>
                        )}
                        {rec && rec.links.length > 0 && (
                          <div style={{ marginTop: '12px' }}>
                            <h5 style={{ margin: '0 0 6px', fontSize: '12px', fontWeight: 700, color: 'var(--color-primary-dark)', display: 'flex', alignItems: 'center', gap: '6px' }}>
                              <Pin size={13} /> Recommended study
                              {rec.concepts.length > 0 && (
                                <span style={{ fontWeight: 500, color: 'var(--color-text-light)' }}>
                                  — {rec.concepts.map(c => c.name).join(', ')}
                                </span>
                              )}
                            </h5>
                            <div style={{ display: 'flex', flexDirection: 'column', gap: '6px' }}>
                              {rec.links.map((l, i) => <StudyLinkRow key={i} link={l} />)}
                            </div>
                          </div>
                        )}
                      </>
                    );
                  })()}
                </div>
              </div>
            </div>
          );
        })}
      </div>
    </div>
  );
};
