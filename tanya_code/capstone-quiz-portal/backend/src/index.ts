import dotenv from 'dotenv';
// Load environment variables before anything reads them (e.g. the Prisma client)
dotenv.config();

import { app } from './app';
import { connectRedis } from './config/redis';
import { initCronJobs } from './services/cronService';
import { generateExcelTemplate } from './services/templateGenerator';

const PORT = process.env.PORT || 5000;

const bootstrap = async () => {
  try {
    // 0. Generate excel bulk upload template
    generateExcelTemplate();

    // 1. Attempt Redis connection (non-fatal, has fallback)
    try {
      await connectRedis();
    } catch (redisErr) {
      console.warn('Redis unavailable — using in-memory fallback for quiz progress.');
    }

    // 2. Initialize Cron Jobs
    initCronJobs();

    // 3. Start Express Server
    app.listen(PORT, () => {
      console.log(`\n🚀 Synapse Physics Backend running on port ${PORT}`);
      console.log(`📁 Uploads: http://localhost:${PORT}/uploads/`);
      console.log(`❤️  Health: http://localhost:${PORT}/health\n`);
    });
  } catch (error) {
    console.error('Failed to bootstrap backend service:', error);
    process.exit(1);
  }
};

bootstrap();
