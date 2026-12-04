import React, { useState } from 'react';
import { useNavigate } from 'react-router-dom';
import { useAuth } from '../context/AuthContext';
import client from '../api/client';
import logo from '../assets/Synapse_logo.png';
import { IconChart, IconSpark, IconShield, IconBook, IconUser } from '../components/Icons';

export const Login: React.FC = () => {
  const [isRegister, setIsRegister] = useState(false);
  const [username, setUsername] = useState('');
  const [email, setEmail] = useState('');
  const [password, setPassword] = useState('');
  const [role, setRole] = useState<'STUDENT' | 'TEACHER'>('STUDENT');
  const [loginIdentifier, setLoginIdentifier] = useState('');
  const [error, setError] = useState('');
  const [success, setSuccess] = useState('');
  const [submitting, setSubmitting] = useState(false);

  const { login } = useAuth();
  const navigate = useNavigate();

  const handleToggle = () => {
    setIsRegister(!isRegister);
    setError('');
    setSuccess('');
    setUsername('');
    setEmail('');
    setPassword('');
    setLoginIdentifier('');
  };

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    setError('');
    setSuccess('');
    setSubmitting(true);

    try {
      if (isRegister) {
        const res = await client.post('/auth/signup', { username, email, password, role });
        setSuccess('Account created. Taking you to your dashboard…');
        setTimeout(() => {
          login(res.data.token, res.data.user);
          navigate(res.data.user.role === 'TEACHER' ? '/teacher/dashboard' : '/student/dashboard');
        }, 1200);
      } else {
        const res = await client.post('/auth/login', { loginIdentifier, password });
        login(res.data.token, res.data.user);
        navigate(res.data.user.role === 'TEACHER' ? '/teacher/dashboard' : '/student/dashboard');
      }
    } catch (err: any) {
      setError(err.response?.data?.error || 'Authentication failed. Please check your credentials.');
    } finally {
      setSubmitting(false);
    }
  };

  return (
    <div className="auth-shell animate-fade-in">
      {/* ── Brand panel ─────────────────────────────── */}
      <aside className="auth-aside">
        <svg className="auth-orbit" viewBox="0 0 200 200" fill="none" stroke="rgba(224,174,102,0.35)" strokeWidth="0.5" aria-hidden>
          <ellipse cx="100" cy="100" rx="95" ry="38" />
          <ellipse cx="100" cy="100" rx="95" ry="38" transform="rotate(60 100 100)" />
          <ellipse cx="100" cy="100" rx="95" ry="38" transform="rotate(120 100 100)" />
          <circle cx="100" cy="100" r="5" fill="rgba(224,174,102,0.5)" stroke="none" />
        </svg>

        <div className="auth-brand">
          <span className="brand-logo brand-logo-lg"><img src={logo} alt="Synapse logo" /></span>
          <div>
            <div className="brand-name brand-name-xl">Synapse</div>
            <div className="brand-sub">Physics · Class 10</div>
          </div>
        </div>

        <div>
          <h2 className="auth-quote">Physics that adapts to <em>how you learn.</em></h2>
          <div className="auth-features">
            <div className="auth-feature">
              <span className="auth-feature-icon"><IconChart size={15} /></span>
              <span><strong>Adaptive mastery tracking</strong>IRT ability scores and BKT mastery update after every answer.</span>
            </div>
            <div className="auth-feature">
              <span className="auth-feature-icon"><IconSpark size={15} /></span>
              <span><strong>An AI tutor grounded in NCERT</strong>Socratic hints that point you to the concept, not just the answer.</span>
            </div>
            <div className="auth-feature">
              <span className="auth-feature-icon"><IconShield size={15} /></span>
              <span><strong>Built for the classroom</strong>Teachers see class-wide gaps and generate PTM reports in one click.</span>
            </div>
          </div>
        </div>

        <div className="auth-foot">© {new Date().getFullYear()} Synapse Physics · NCERT-aligned curriculum</div>
      </aside>

      {/* ── Form ─────────────────────────────────────── */}
      <main className="auth-main">
        <div className="auth-card animate-fade-up">
          <div className="eyebrow" style={{ marginBottom: 10 }}>{isRegister ? 'Get started' : 'Sign in'}</div>
          <h1 className="header-title" style={{ fontSize: 30 }}>
            {isRegister ? 'Create your account' : 'Welcome back'}
          </h1>
          <p className="header-subtitle" style={{ marginBottom: 28 }}>
            {isRegister
              ? 'Join the Class 10 Physics adaptive learning platform.'
              : 'Sign in to continue where you left off.'}
          </p>

          {error && <div className="alert alert-danger" style={{ marginBottom: 20 }}>{error}</div>}
          {success && <div className="alert alert-success" style={{ marginBottom: 20 }}>{success}</div>}

          <form onSubmit={handleSubmit}>
            {isRegister && (
              <div className="form-group">
                <label className="form-label" htmlFor="role">I am a</label>
                <div className="segmented" id="role" role="radiogroup">
                  <button type="button" role="radio" aria-checked={role === 'STUDENT'} className={role === 'STUDENT' ? 'active' : ''} onClick={() => setRole('STUDENT')}>
                    <IconBook size={15} /> Student
                  </button>
                  <button type="button" role="radio" aria-checked={role === 'TEACHER'} className={role === 'TEACHER' ? 'active' : ''} onClick={() => setRole('TEACHER')}>
                    <IconUser size={15} /> Teacher
                  </button>
                </div>
              </div>
            )}

            {isRegister && (
              <div className="form-group">
                <label className="form-label" htmlFor="username">Username</label>
                <input id="username" type="text" className="form-input" placeholder="e.g. arjun_class10"
                  value={username} onChange={(e) => setUsername(e.target.value)} autoComplete="username" required />
              </div>
            )}

            {isRegister ? (
              <div className="form-group">
                <label className="form-label" htmlFor="email">School email</label>
                <input id="email" type="email" className="form-input" placeholder="you@school.edu.in"
                  value={email} onChange={(e) => setEmail(e.target.value)} autoComplete="email" required />
              </div>
            ) : (
              <div className="form-group">
                <label className="form-label" htmlFor="identifier">Email or username</label>
                <input id="identifier" type="text" className="form-input" placeholder="you@school.edu.in"
                  value={loginIdentifier} onChange={(e) => setLoginIdentifier(e.target.value)} autoComplete="username" required />
              </div>
            )}

            <div className="form-group">
              <label className="form-label" htmlFor="password">Password</label>
              <input id="password" type="password" className="form-input" placeholder="Enter your password"
                value={password} onChange={(e) => setPassword(e.target.value)}
                autoComplete={isRegister ? 'new-password' : 'current-password'} required />
            </div>

            <button type="submit" className="btn btn-primary" style={{ width: '100%', height: 44, marginTop: 6, fontSize: 14 }} disabled={submitting}>
              {submitting ? 'Please wait…' : isRegister ? 'Create account' : 'Sign in'}
            </button>
          </form>

          {!isRegister && (
            <div className="demo-box">
              <div style={{ fontWeight: 600, color: 'var(--ink-soft)', marginBottom: 4 }}>Demo accounts</div>
              Student — <code>student@quiz.com</code> / <code>password123</code><br />
              Teacher — <code>teacher@quiz.com</code> / <code>password123</code>
            </div>
          )}

          <p style={{ textAlign: 'center', marginTop: 24, fontSize: 13.5, color: 'var(--ink-muted)' }}>
            {isRegister ? 'Already have an account? ' : 'New to Synapse? '}
            <button type="button" className="link-btn" onClick={handleToggle}>
              {isRegister ? 'Sign in' : 'Create an account'}
            </button>
          </p>
        </div>
      </main>
    </div>
  );
};
