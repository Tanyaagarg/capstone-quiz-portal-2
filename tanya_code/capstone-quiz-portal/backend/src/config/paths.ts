import path from 'path';

// Where uploaded images and the Excel template are stored.
// UPLOAD_DIR lets read-only hosts (e.g. Vercel, which only allows /tmp) point it elsewhere.
export const uploadsDir = process.env.UPLOAD_DIR || path.join(process.cwd(), 'uploads');
