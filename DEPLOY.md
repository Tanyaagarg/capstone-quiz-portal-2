# Deploying Synapse Physics for free (Vercel)

The whole site runs on Vercel's free **Hobby** plan, and you don't need a credit card.
The React frontend is served as static files. The Express backend runs as one serverless
function (`tanya_code/capstone-quiz-portal/api/index.js`), on the same address.

## Steps

1. Sign up at <https://vercel.com/signup> with **Continue with GitHub** and pick the Hobby plan.
2. Click **Add New… → Project** and import **capstone-quiz-portal-2**.
3. Set **Root Directory** to `tanya_code/capstone-quiz-portal`. Leave the other settings
   alone, because `vercel.json` provides them.
4. Optional: under **Environment Variables**, set `JWT_SECRET` to a long random string.
5. Click **Deploy**. The site goes live at `https://<project>.vercel.app`.

Demo accounts (all use the password `password123`): `student@quiz.com` and `teacher@quiz.com`.

Every push to `main` redeploys the site.

## Free-plan limits

- **Data resets.** The database shipped in the repo (`backend/prisma/dev.db`) is copied
  to `/tmp` each time the function starts cold. New sign-ups, attempts and edits disappear
  when that instance is recycled. For data that persists, use free Postgres on <https://neon.tech>
  (this needs a schema change).
- **No ML engine / AI tutor model.** The backend falls back to simple scoring.
- **No cron jobs, and no Redis.** Quiz progress uses the in-memory fallback.

## Updating the content

Run `backend/scripts/import_csv_content.ts` locally, commit `backend/prisma/dev.db`, and push.
