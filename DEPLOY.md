# Deploying for free: Neon + Render + Vercel

Browser → Vercel (website; passes `/api` on to Render) → Render (backend) → Neon (database).
The browser only ever sees the Vercel address, so sign-in cookies just work.

Uploaded PDFs sit on Render's temporary disk. That is fine: once a PDF is processed its text lives
in the database. A restart only means a *failed* upload can't be retried, so upload it again.
To keep the files, or to run the worker as its own service, see "Keeping files and a separate
worker" at the end.

## 0. Put the code on GitHub
Merge your work into `main` (Render and Vercel deploy from GitHub).

## 1. Database (Neon)
1. Sign up at neon.tech and create a project (region near you).
2. Copy the **direct** connection string (turn "Pooled connection" off).
3. Change its start from `postgresql://` to `postgresql+psycopg://`. Keep `?sslmode=require`.
   The first start of the backend creates the tables and the `vector` extension itself.

## 2. Backend (Render)
1. Sign up at render.com, then **New → Blueprint**, and pick this repository (it reads `render.yaml`).
2. Fill the four secrets it asks for:
   - `DATABASE_URL`: from step 1
   - `GEMINI_API_KEY`: your own key (not a shared one)
   - `CORS_ORIGINS`: your Vercel address, e.g. `https://my-app.vercel.app` (you can edit it after step 3)
   - `GOOGLE_CLIENT_ID`: leave empty to skip Google sign-in
   - `ADMIN_EMAILS`: the sign-in email(s) allowed to open the admin dashboard (comma-separated). Empty means nobody; it is only read at startup, so redeploy after changing it
3. Deploy. Note the address, e.g. `https://pdf-rag-api.onrender.com`.
   Check `https://<it>/api/v1/health/ready` shows `{"status":"ready"}`.

## 3. Website (Vercel)
1. In `frontend/vercel.json` replace `YOUR-RENDER-SERVICE.onrender.com` with your Render host, commit, push.
2. On vercel.com: **Add New → Project**, pick this repository, set **Root Directory** to `frontend`.
   Leave the environment variables empty (the site calls its own address).
3. Deploy. Copy the address into Render's `CORS_ORIGINS` if it differs from what you typed.

## 4. Keep it awake (optional, free)
Render's free service sleeps after ~15 minutes idle; the next visit then waits 30 to 60 seconds.
At uptimerobot.com add an HTTP monitor on `https://<render-host>/api/v1/health/live`, every 5 minutes.

## 5. Google sign-in (optional)
In Google Cloud → Credentials → your Web OAuth client, add your Vercel address under
"Authorised JavaScript origins", and put the client id in Render's `GOOGLE_CLIENT_ID`.

## Free-plan limits to know
- Gemini free tier: low request limits, and Google may use free-tier content to improve its products.
  Don't upload confidential PDFs.
- Neon free: about 0.5 GB and it pauses when idle (wakes in about a second).
- Render free: sleeps when idle (see step 4).

## Keeping files and a separate worker
Needed for large rulebooks (an administrator may upload up to 200 MB and 1,500 pages) and when
the API and the worker run on different machines.
1. Create a bucket on any S3-compatible store (Cloudflare R2 and Backblaze B2 have free tiers) and
   a key that can read and write it.
2. On the backend set `STORAGE_BACKEND=s3`, `S3_BUCKET`, `S3_ENDPOINT_URL` (empty for AWS),
   `S3_REGION` if the provider needs one, `S3_ACCESS_KEY_ID` and `S3_SECRET_ACCESS_KEY`.
3. To run the worker apart (a paid Render plan, or any host): set `WORKER_ENABLED=false` on the
   API and start the same image with `python -m app.worker` and the same settings. The commented
   worker at the end of `render.yaml` does this. Locally, `docker compose --profile api up -d --build`
   starts the database, the API and a worker.
