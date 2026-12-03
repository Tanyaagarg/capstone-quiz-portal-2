import React from 'react';
import { useLocation } from 'react-router-dom';
import { useAuth } from '../context/AuthContext';
import { IconCalendar } from './Icons';

const TITLES: Array<[RegExp, string]> = [
  [/^\/student\/dashboard/, 'Overview'],
  [/^\/student\/chapters/, 'My Modules'],
  [/^\/student\/quiz\//, 'Quiz'],
  [/^\/student\/results\//, 'Results'],
  [/^\/student\/study\/.+/, 'Study'],
  [/^\/student\/study/, 'Study Material'],
  [/^\/student\/(skill-tree|knowledge-graph)/, 'Skill Tree'],
  [/^\/student\/ai-tutor/, 'AI Tutor'],
  [/^\/teacher\/dashboard/, 'Overview'],
  [/^\/teacher\/chapters/, 'Chapters'],
  [/^\/teacher\/quizzes/, 'Quizzes'],
  [/^\/teacher\/analytics\/student/, 'Student Analytics'],
  [/^\/teacher\/analytics\/quiz/, 'Quiz Analytics'],
  [/^\/teacher\/knowledge-graph/, 'Knowledge Graph'],
  [/^\/profile/, 'Profile'],
];

export const TopBar: React.FC = () => {
  const { pathname } = useLocation();
  const { user } = useAuth();
  const title = TITLES.find(([re]) => re.test(pathname))?.[1] ?? '';
  const area = user?.role === 'TEACHER' ? 'Teacher' : 'Student';
  const today = new Date().toLocaleDateString(undefined, { weekday: 'short', day: 'numeric', month: 'short' });

  return (
    <header className="topbar">
      <div className="topbar-crumbs">
        <span>{area}</span>
        <span className="sep">/</span>
        <strong>{title}</strong>
      </div>
      <div className="topbar-right">
        <span style={{ display: 'inline-flex', alignItems: 'center', gap: 6 }}>
          <IconCalendar size={14} /> {today}
        </span>
        <span className="topbar-pill"><span className="status-dot" /> NCERT 2025–26</span>
      </div>
    </header>
  );
};
