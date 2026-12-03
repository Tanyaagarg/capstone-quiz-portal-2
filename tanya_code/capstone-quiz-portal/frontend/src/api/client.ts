import axios from 'axios';

/**
 * Backend location.
 * - Local dev: defaults to http://localhost:5000
 * - Production: set VITE_API_URL at build time, either a full URL
 *   (https://my-api.onrender.com) or a bare host (my-api.onrender.com).
 */
const rawApi = (import.meta.env.VITE_API_URL as string | undefined)?.trim().replace(/\/+$/, '');
// No VITE_API_URL: dev talks to the local backend; a production build assumes the API
// is served from the same site (as on Vercel, where /api/* goes to the backend function).
export const SERVER_ORIGIN = !rawApi
  ? (import.meta.env.DEV ? 'http://localhost:5000' : window.location.origin)
  : /^https?:\/\//.test(rawApi)
    ? rawApi.replace(/\/api$/, '')
    : `https://${rawApi.replace(/\/api$/, '')}`;

const API_BASE_URL = `${SERVER_ORIGIN}/api`;

const client = axios.create({
  baseURL: API_BASE_URL,
  headers: {
    'Content-Type': 'application/json',
  },
});

// Interceptor to inject the JWT auth token
client.interceptors.request.use(
  (config) => {
    const token = localStorage.getItem('quiz_token');
    if (token) {
      config.headers.Authorization = `Bearer ${token}`;
    }
    return config;
  },
  (error) => {
    return Promise.reject(error);
  }
);

// Interceptor to handle responses and auto-logout on token expiration
client.interceptors.response.use(
  (response) => response,
  (error) => {
    if (error.response) {
      const status = error.response.status;
      // 401 Unauthorized or 403 Forbidden token issues
      if (status === 401 || (status === 403 && error.response.data?.error === 'Token is invalid or expired')) {
        localStorage.removeItem('quiz_token');
        localStorage.removeItem('quiz_user');
        // Simple redirect to login if we are in browser environment
        if (typeof window !== 'undefined' && !window.location.pathname.endsWith('/login')) {
          window.location.href = '/login';
        }
      }
    }
    return Promise.reject(error);
  }
);

export default client;
