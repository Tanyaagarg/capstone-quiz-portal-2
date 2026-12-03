# Deploying Synapse Physics for free (Render)

This puts the site online at a public `https://….onrender.com` address using only
Render's **free** plan. No credit card is needed.

What gets deployed:

| Part | Render service | Plan |
|------|----------------|------|
| React frontend | `synapse-frontend` (static site) | Free |
| Node + Express backend | `synapse-backend` (web service) | Free |
| Python ML engine | not deployed (needs ~2 GB RAM) | — |

Everything is described in [`render.yaml`](render.yaml), so Render sets it all up in one go.

---

## Steps (about 10 minutes)

1. **Create a Render account** at <https://render.com> → *Get Started* → **Sign up with GitHub**.
   Allow Render to access the `capstone-quiz-portal-2` repository when asked.

2. In the Render dashboard click **New +** → **Blueprint**.

3. Pick the **capstone-quiz-portal-2** repository. Render reads `render.yaml` and shows two
   services: `synapse-backend` and `synapse-frontend`, both on the **Free** plan.

4. Give the blueprint a name (e.g. `synapse`) and click **Apply** (or **Deploy Blueprint**).

5. Wait for both services to show **Live** (first build takes ~5 minutes).
   The backend is built first; the frontend picks up the backend's address automatically.

6. Open the **synapse-frontend** service and click its URL
   (something like `https://synapse-frontend.onrender.com`). That's your site.

   Log in with the demo accounts:
   - Student: `student@quiz.com` / `password123`
   - Teacher: `teacher@quiz.com` / `password123`

From now on, every push to `main` redeploys automatically.

---

## What to expect on the free plan

- **First visit after a quiet period is slow.** The free backend sleeps after ~15 minutes
  with no visitors; the next request takes ~50 seconds while it wakes up. Open the site a
  minute before a demo.
- **New data does not survive a restart.** Free services have no permanent disk. The
  database shipped in the repo (`backend/prisma/dev.db`: 6 chapters, 24 topics,
  528 questions, demo accounts) is restored every time the backend restarts or wakes up.
  New sign-ups, quiz attempts and teacher edits are lost at that point.
- **No adaptive ML engine / AI tutor model.** The backend falls back to simple scoring when
  the Python engine is unreachable, so quizzes and dashboards still work.

## Updating the content

Run the CSV import locally (see the backend's `scripts/import_csv_content.ts`), commit the
updated `backend/prisma/dev.db`, and push to `main`. Render redeploys with the new content.

## If you later need data to persist (still free)

Create a free Postgres database on <https://neon.tech>, switch `provider` in
`backend/prisma/schema.prisma` from `sqlite` to `postgresql`, set the backend's
`DATABASE_URL` on Render to the Neon connection string, and load the content with the
import script. This needs a schema change and a re-seed, so it's a separate step.

## Troubleshooting

- **Site loads but login fails / "Network Error":** the backend is probably still waking up.
  Wait a minute and retry. If it persists, open `synapse-backend` → *Logs*.
- **Page refresh shows "Not Found":** check that `synapse-frontend` → *Redirects/Rewrites*
  has a rewrite from `/*` to `/index.html` (the blueprint adds it).
- **Frontend calls the wrong address:** in `synapse-frontend` → *Environment*, `VITE_API_URL`
  should be the backend's host (e.g. `synapse-backend.onrender.com`). After changing it,
  click *Manual Deploy* → *Clear build cache & deploy*.
