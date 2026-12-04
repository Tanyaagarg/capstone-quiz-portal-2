import React from 'react';
import { NavLink } from 'react-router-dom';
import { useAuth } from '../context/AuthContext';
import {
  IconHome, IconBook, IconTree, IconSpark, IconUser,
  IconGrid, IconLayers, IconUpload, IconGraph, IconLogout, IconCalendar,
} from './Icons';
import logo from '../assets/Synapse_logo.png';

const linkClass = ({ isActive }: { isActive: boolean }) => `nav-link ${isActive ? 'active' : ''}`;

export const Sidebar: React.FC = () => {
  const { user, logout } = useAuth();

  if (!user) return null;
  const isTeacher = user.role === 'TEACHER';

  // XP progress within the current level (100 XP per level)
  const xp = (user as any).xp ?? 0;
  const xpLevel = Math.floor(xp / 100) + 1;
  const xpInLevel = xp % 100;

  return (
    <aside className="sidebar">
      <NavLink to={isTeacher ? '/teacher/dashboard' : '/student/dashboard'} className="brand">
        <span className="brand-logo"><img src={logo} alt="Synapse logo" /></span>
        <span>
          <div className="brand-name brand-name-lg">Synapse</div>
          <div className="brand-sub">Physics · Class 10</div>
        </span>
      </NavLink>

      <nav style={{ flex: 1, display: 'flex', flexDirection: 'column' }}>
        <div className="sidebar-section">{isTeacher ? 'Teaching' : 'Learn'}</div>
        {isTeacher ? (
          <>
            <NavLink to="/teacher/dashboard" className={linkClass}><IconGrid />Overview</NavLink>
            <NavLink to="/teacher/chapters" className={linkClass}><IconLayers />Chapters</NavLink>
            <NavLink to="/teacher/quizzes" className={linkClass}><IconUpload />Quizzes</NavLink>
            <NavLink to="/teacher/knowledge-graph" className={linkClass}><IconGraph />Knowledge Graph</NavLink>
          </>
        ) : (
          <>
            <NavLink to="/student/dashboard" className={linkClass}><IconHome />Overview</NavLink>
            <NavLink to="/student/chapters" className={linkClass}><IconBook />My Modules</NavLink>
            <NavLink to="/student/history" className={linkClass}><IconCalendar />Quiz History</NavLink>
            <NavLink to="/student/skill-tree" className={linkClass}><IconTree />Skill Tree</NavLink>
            <NavLink to="/student/ai-tutor" className={linkClass}><IconSpark />AI Tutor</NavLink>
          </>
        )}

        <div className="sidebar-section">Account</div>
        <NavLink to="/profile" className={linkClass}><IconUser />Profile</NavLink>
      </nav>

      <div className="sidebar-user">
        <div className="sidebar-user-row">
          <div className={`avatar ${isTeacher ? 'teacher' : ''}`}>
            {user.username.substring(0, 2).toUpperCase()}
          </div>
          <div style={{ minWidth: 0 }}>
            <div className="sidebar-user-name">{user.username}</div>
            <div className="sidebar-user-role">{isTeacher ? 'Teacher' : 'Student'} · Class 10</div>
          </div>
          <button className="logout-btn" onClick={logout} title="Log out" aria-label="Log out">
            <IconLogout size={16} />
          </button>
        </div>

        {!isTeacher && (
          <div className="sidebar-xp">
            <div className="sidebar-xp-row">
              <span>Level {xpLevel}</span>
              <span style={{ color: '#E0AE66' }}>{xp} XP</span>
            </div>
            <div className="xp-bar-track">
              <div className="xp-bar-fill" style={{ width: `${xpInLevel}%` }} />
            </div>
          </div>
        )}
      </div>
    </aside>
  );
};
