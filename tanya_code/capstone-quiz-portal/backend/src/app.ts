import express from 'express';
import cors from 'cors';
import fs from 'fs';
import routes from './routes';
import { uploadsDir } from './config/paths';

// The Express app without starting a server, so it can run on a normal Node host
// (src/index.ts calls listen) or as a Vercel serverless function (../api/index.js).
export const app = express();

// CORS_ORIGIN: comma-separated list of allowed site URLs. Unset = allow any origin.
const allowedOrigins = (process.env.CORS_ORIGIN || '').split(',').map((o) => o.trim()).filter(Boolean);
app.use(cors({
  origin: allowedOrigins.length ? allowedOrigins : '*',
  methods: ['GET', 'POST', 'PUT', 'DELETE', 'PATCH', 'OPTIONS'],
  allowedHeaders: ['Content-Type', 'Authorization']
}));

app.use(express.json());

// Uploaded question images
if (!fs.existsSync(uploadsDir)) {
  fs.mkdirSync(uploadsDir, { recursive: true });
}
app.use('/uploads', express.static(uploadsDir));

app.use('/api', routes);

app.get('/health', (req, res) => {
  res.json({ status: 'ok', timestamp: new Date() });
});

export default app;
