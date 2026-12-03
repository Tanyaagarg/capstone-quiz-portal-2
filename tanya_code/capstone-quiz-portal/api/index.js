// Vercel serverless entry: runs the whole Express backend as one function.
// Vercel's filesystem is read-only except /tmp, so the bundled SQLite database is
// copied there on cold start. Changes (sign-ups, attempts, edits) last only until
// the function instance is recycled; the shipped content and demo accounts always return.
const fs = require('fs');
const path = require('path');

if (process.env.VERCEL) {
  const src = path.join(__dirname, '..', 'backend', 'prisma', 'dev.db');
  const dst = '/tmp/dev.db';
  if (!fs.existsSync(dst)) fs.copyFileSync(src, dst);
  process.env.DATABASE_URL = 'file:/tmp/dev.db';
  process.env.UPLOAD_DIR = process.env.UPLOAD_DIR || '/tmp/uploads';
}

const { app } = require('../backend/dist/app');

try {
  require('../backend/dist/services/templateGenerator').generateExcelTemplate();
} catch (e) {
  console.warn('Template generation skipped:', e.message);
}

module.exports = app;
