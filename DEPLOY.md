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
Needed for large rulebooks (an administrator may upload up to 200 MB and 1,500 pages), to keep
uploaded files across restarts, and whenever the API and the worker run on different machines.

### Local disk or an object store

| | `STORAGE_BACKEND=local` (default) | `STORAGE_BACKEND=s3` | `STORAGE_BACKEND=gcs` |
| --- | --- | --- | --- |
| Where files live | `UPLOAD_DIR` on the server | A bucket on AWS S3, Cloudflare R2, Backblaze B2 or MinIO | A Google Cloud Storage bucket |
| Survives a restart | Only on a persistent disk (Render's free disk is wiped) | Yes | Yes |
| API and worker apart | Only if both mount the same disk (as `docker-compose.yml` does) | Yes, give both the same `S3_*` settings | Yes, give both the same `GCS_*` settings |
| Privacy check at start | None | In production the API and worker refuse to start on a public bucket | The same, plus a warning if soft delete keeps deleted files |
| Cleanup of orphaned files | The same sweep (below) | The same sweep, plus the bucket's lifecycle rule | The same sweep, plus soft delete set as below |

One store per deployment: the app reads and writes only the one `STORAGE_BACKEND` names. The
API and the worker build storage from the same settings. Give them identical `STORAGE_*` and
`S3_*` or `GCS_*` values, or the worker will not find what the API stored. Google Cloud Storage
is set up in its own section below; the next sections are for S3-compatible stores.

### Production settings

| Variable | Value |
| --- | --- |
| `STORAGE_BACKEND` | `s3` |
| `S3_BUCKET` | the bucket name |
| `S3_PREFIX` | optional folder, for example `evidrion`; keeps this app's objects apart |
| `S3_ENDPOINT_URL` | empty for AWS; `https://<account id>.r2.cloudflarestorage.com` for R2; `https://s3.<region>.backblazeb2.com` for B2. Must be `https` in production |
| `S3_REGION` | AWS: the bucket's region (`ap-south-1`, …). R2: `auto` (used by itself when the endpoint is R2 and this is empty). B2: the region in the endpoint (`us-west-004`, …) |
| `S3_ACCESS_KEY_ID`, `S3_SECRET_ACCESS_KEY` | the restricted key below. On AWS inside EC2/ECS/Lambda leave both empty to use the instance role |
| `S3_ADDRESSING_STYLE` | `auto`; `path` for MinIO |
| `S3_CHECKSUMS` | `auto` (sends upload checksums on AWS, only where required elsewhere); set `when_required` if a provider rejects uploads with a checksum error |
| `S3_CONNECT_TIMEOUT_SECONDS`, `S3_READ_TIMEOUT_SECONDS`, `S3_MAX_ATTEMPTS` | `5`, `60`, `5` |
| `STORAGE_REQUIRE_PRIVATE` | `true` (`S3_REQUIRE_PRIVATE`, the earlier name, still works) |
| `STORAGE_RECONCILE_HOURS`, `STORAGE_ORPHAN_GRACE_HOURS` | `24`, `6` |

Secrets go into the host's secret settings (Render: "sync: false" values), never into files.
The secret key is held as a secret value, removed from every log line, and never included in
an error: storage errors carry only the provider's error code (`AccessDenied`, `NoSuchBucket`)
or the kind of network failure.

### The bucket must be private
Uploaded files are officers' case papers and rulebooks. Nothing in the bucket should be
readable without credentials; the app serves every file through the API, which checks who is
asking, and never hands out bucket links.
- **AWS S3**: keep *Block Public Access* on (all four settings), *Object Ownership* "Bucket owner
  enforced" (ACLs off), no bucket policy granting `Principal: "*"`, default encryption on
  (SSE-S3 is enough). **Versioning off**, or a lifecycle rule that expires noncurrent versions
  after one day: with versioning on, a deleted document's PDF stays as an old version.
- **Cloudflare R2**: buckets are private unless you turn on public access. Leave the r2.dev
  address and custom domains *disabled* for this bucket.
- **Backblaze B2**: bucket type *Private*. B2 keeps earlier versions of a file by default and a
  delete through the S3 API only hides the file: add the lifecycle setting
  `daysFromHidingToDeleting: 1` (bucket settings, "Keep only the last version") so deleted PDFs
  really go.

Check it: `python -m app.cli storage check` writes, reads and deletes a probe object and tries to
read it with no credentials. It prints `anonymous read: private` and exits 0 when all is well;
`PUBLIC` or a failure exits 1. In production the API and worker run the same check at start and
refuse to run on a public bucket (`STORAGE_REQUIRE_PRIVATE=false` overrides it; don't). If the store
does not answer at start they only log a warning, so a short outage does not become a restart
loop.

### Least-privilege credentials
The app needs to put, get, delete and list objects in its own bucket (and prefix), and to abort
multipart uploads. Nothing else: no bucket creation, policy or ACL changes, no other buckets.

**AWS**: an IAM user (or role) with only this policy. Replace `BUCKET` and `PREFIX` (use `*`
for both `PREFIX` places if you set no `S3_PREFIX`):

```json
{
  "Version": "2012-10-17",
  "Statement": [
    {
      "Sid": "Objects",
      "Effect": "Allow",
      "Action": ["s3:PutObject", "s3:GetObject", "s3:DeleteObject", "s3:AbortMultipartUpload"],
      "Resource": "arn:aws:s3:::BUCKET/PREFIX/*"
    },
    {
      "Sid": "ListOwnPrefix",
      "Effect": "Allow",
      "Action": "s3:ListBucket",
      "Resource": "arn:aws:s3:::BUCKET",
      "Condition": { "StringLike": { "s3:prefix": ["PREFIX/*"] } }
    }
  ]
}
```

`s3:PutObject` covers the multipart steps (create, upload part, complete). If the bucket uses
SSE-KMS instead of SSE-S3, also allow `kms:GenerateDataKey` and `kms:Decrypt` on that key.

**Cloudflare R2**: *R2 → Manage API tokens → Create API token*, permission **Object Read &
Write**, applied to **this bucket only**, no expiry or one you will rotate. Use the token's
*Access Key ID* and *Secret Access Key*. Do not use an *Admin* token.

**Backblaze B2**: *Application Keys → Add a New Application Key*, allowed for **this bucket
only** (and the prefix, if you set one), capabilities `listFiles`, `readFiles`, `writeFiles`,
`deleteFiles`. The key ID is `S3_ACCESS_KEY_ID`, the application key `S3_SECRET_ACCESS_KEY`.

### Cleaning up: what the app does, and what the provider must do

| Leftover | Who removes it | How |
| --- | --- | --- |
| The file of a deleted document | The app | Removed straight away; if the store is down, a `document_deleted` outbox event retries with backoff (about 20 minutes over 8 attempts), then waits as a dead letter: `python -m app.cli outbox dead`, `outbox requeue --all` |
| A file stored by an upload whose database write then failed | The app | Removed straight away; failing that, by the sweep |
| Checkpoints of a finished or deleted job | The app | Removed when the job ends; failing that, by the sweep |
| Anything else no document or unfinished job refers to | The app | The sweep: every `STORAGE_RECONCILE_HOURS` in the worker, or `python -m app.cli storage orphans [--delete]` |
| Parts of a multipart upload cut off by a killed process | **The provider** | A lifecycle rule (below). The app cannot see these parts as objects |
| Old versions / hidden files | **The provider** | Versioning off (AWS) or `daysFromHidingToDeleting` (B2), above |

The sweep only touches keys of the two shapes this app writes (`<16 hex>/<uuid>.pdf` and
`jobs/<uuid>/<attempt>/<step>.json`), only after `STORAGE_ORPHAN_GRACE_HOURS`, and stops without deleting
if more than half of the documents' files would go, since that means `DATABASE_URL` or the bucket
setting is wrong. `storage orphans` without `--delete` only lists.

### Lifecycle rule: abort incomplete multipart uploads after one day
Uploads above 8 MB go up in parts. If the process is killed mid-upload, the parts already sent
stay in the bucket (and are billed) until the provider removes them.

**AWS** (or any provider that accepts the S3 lifecycle API; add `--endpoint-url` for R2):

```json
{
  "Rules": [
    {
      "ID": "abort-incomplete-multipart-uploads",
      "Status": "Enabled",
      "Filter": {},
      "AbortIncompleteMultipartUpload": { "DaysAfterInitiation": 1 }
    }
  ]
}
```

```powershell
aws s3api put-bucket-lifecycle-configuration --bucket BUCKET --lifecycle-configuration file://lifecycle.json
```

This command needs an administrator's credentials, not the app's restricted key. It replaces the
bucket's existing lifecycle rules, so merge them if there are others (such as noncurrent-version
expiry).

**Cloudflare R2**: *R2 → the bucket → Settings → Object lifecycle rules → Add rule*, "Abort
incomplete multipart uploads" after 1 day. If the bucket already has such a rule with a
longer period, shorten it.

**Backblaze B2**: in the bucket's lifecycle settings use a custom rule with
`daysFromStartingToCancelingUnfinishedLargeFiles: 1` (together with `daysFromHidingToDeleting: 1`).

### Google Cloud Storage
The app talks to GCS through Google's own client library (`STORAGE_BACKEND=gcs`), not through
GCS's S3-compatible endpoint, so no HMAC keys are needed.

| Variable | Value |
| --- | --- |
| `STORAGE_BACKEND` | `gcs` |
| `GCS_BUCKET` | the bucket name |
| `GCS_PREFIX` | optional folder, for example `evidrion` |
| `GCS_PROJECT` | the project id; optional when the credentials name it |
| `GCS_CREDENTIALS_FILE` | **On Google Cloud** (Cloud Run, GKE, Compute Engine): leave empty; the service's own service account is used and there is no key to store. **Elsewhere** (Render, a VM outside Google): the path of a service-account key file, kept as a secret file (Render: *Secret Files*, then `/etc/secrets/<name>.json`). `GOOGLE_APPLICATION_CREDENTIALS` works too |
| `GCS_CONNECT_TIMEOUT_SECONDS`, `GCS_READ_TIMEOUT_SECONDS` | `5`, `60` |
| `GCS_RETRY_SECONDS` | `120`: how long one call keeps retrying throttling, 5xx and connection errors |
| `STORAGE_REQUIRE_PRIVATE` | `true` |
| `GCS_ENDPOINT_URL`, `GCS_ANONYMOUS` | emulator only; refused in production |

Errors carry only the exception type and HTTP status (`Forbidden 403`), never Google's message
or a token. A key file is read by Google's library and never logged.

**Create the bucket private** (an administrator, once):

```powershell
gcloud storage buckets create gs://BUCKET --location=asia-south1 --uniform-bucket-level-access --public-access-prevention
```

`asia-south1` is Mumbai; use the region the department requires. *Uniform bucket-level access*
turns object ACLs off and *public access prevention* refuses any grant to `allUsers`. Leave
*Object Versioning* off: with it on, a deleted document's PDF stays as a noncurrent version.

**Soft delete: decide, then set it.** New GCS buckets keep every deleted *or overwritten*
object for 7 days by default. During that time the object is invisible to the app (reads say
"not found", the sweep does not list it) but anyone with restore permission can bring it back,
and it is billed. The app cannot purge it early. That covers deleted case papers, a failed
document's PDF rewritten on retry, and every job's checkpoints (tens of MB for a long rulebook).
Choose one:
- **Deletes are final** (recommended unless the department wants a recovery window):

  ```powershell
  gcloud storage buckets update gs://BUCKET --clear-soft-delete
  ```

- **Keep a recovery window**: leave it (or set `--soft-delete-duration`), and record that a
  deleted document stays recoverable, and billed, for that long.

Check it with `gcloud storage buckets describe gs://BUCKET`. `python -m app.cli storage check`
prints `soft delete: N days` when the app's account may read the bucket's settings, and the API
and worker log `storage_soft_delete_on` at start in production when it is above 0.

**Least-privilege account.** Create a service account for the app and grant it, on this bucket
only (not the project), *Storage Object User* (`roles/storage.objectUser`): create, read, list
and delete objects, nothing on the bucket's settings. Optionally also *Storage Legacy Bucket
Reader* (`roles/storage.legacyBucketReader`) so the check can report soft delete.

```powershell
gcloud storage buckets add-iam-policy-binding gs://BUCKET --member=serviceAccount:APP_SA_EMAIL --role=roles/storage.objectUser
```

On Cloud Run, deploy the API and the worker with `--service-account=APP_SA_EMAIL`. Elsewhere,
create one key for that account, store it as a secret file, and rotate it as the department's
policy requires.

**Interrupted uploads.** Uploads above 8 MB are resumable uploads in 8 MB pieces. A killed
upload creates no object; its session expires on Google's side after about a week. No
lifecycle rule is needed (GCS's "abort incomplete multipart upload" rule is for the XML API,
which the app does not use).

**Moving from S3 to GCS, or back.** Keys are the same on every store and the database holds only
keys, so moving is a copy and a settings change: stop uploads and the worker, copy the bucket
(Google's *Storage Transfer Service* copies from S3 directly), switch the settings on the API
and the worker, then run `storage check` and `storage orphans`. Nothing in the database changes.

### Running the worker apart
Set `WORKER_ENABLED=false` on the API and start the same image with `python -m app.worker` and the
same settings. The commented worker at the end of `render.yaml` does this (not on Render's free
plan). Locally, `docker compose --profile api up -d --build` starts the database, the API and a
worker sharing one uploads volume.

### After upgrading: documents uploaded before drafting

Drafting checks every fact against the order's page text, which the app keeps from this version
on. A PDF processed before has none, and starting a draft from it says to process it again.
Once, after deploying, queue them all (the worker reads them again; nothing else changes):

```
python -m app.cli documents reprocess --dry-run   # list them
python -m app.cli documents reprocess
```

Drafting sends the order's text to the configured model. Court papers are confidential. With
Sarvam, set a retention period first (see "Using Sarvam"). With Gemini, use a paid Gemini or Vertex
AI key, not the free tier, which may use what it is sent.

## Using Sarvam

1. In Render add `SARVAM_API_KEY`. In `render.yaml` set `LLM_PROVIDER` and `EMBEDDING_PROVIDER` to
   `sarvam`. Add the key first: without it the app refuses to start.
2. Delete each document and upload it again (uploading alone returns the stored copy). Search data
   made with Gemini cannot be used with Sarvam.
3. In Sarvam, open **Settings → Workspace → Data policy** and choose a retention period. Until you
   do, it keeps what it is sent indefinitely. Do this before sending court papers.

Sarvam counts requests, not chunks: one request carries `EMBEDDING_BATCH_SIZE` chunks, paced at
`SARVAM_EMBEDDING_REQUESTS_PER_MINUTE`. `SARVAM_API_KEY` can hold several keys
separated by commas; when one is out of credits or refused, the next is used, and the log says
`sarvam_key_set_aside` with the key's place in the list. When every key is out of credits, documents
pause and carry on after a top-up. The rest of this file's advice on limits is about Gemini.

The built-in Education Manual appears only with Sarvam embeddings. On the first start after the
switch it shows as being set up for a minute or so; the log says `library_book_loaded` when it is
done. It survives restarts, because it is in the database and not in the upload folder.

## Long documents and the AI limits

Every chunk of a PDF counts as one Gemini request, so a 500-page manual is several thousand. The
app sends at most `EMBEDDING_TEXTS_PER_MINUTE` (90, for the free tier), saves each part, and
pauses when the daily limit is spent, trying again every `JOB_QUOTA_PAUSE_MINUTES`.

- On a paid key, raise `EMBEDDING_TEXTS_PER_MINUTE` to the project's limit, or set 0 for none.
- Limits belong to the Google Cloud project, not the key: a second key from it adds nothing.
- To share the work between projects you are entitled to use, set `GEMINI_API_KEY_1`,
  `GEMINI_API_KEY_2` and so on, one key per project. If two keys belong to the same project, give
  both the same `GEMINI_PROJECT_<n>` name so they share one pace. A key pasted into two slots is
  used once, and the log says which slot was ignored (`gemini_key_repeated`). All projects use the same embedding model, so the
  stored vectors stay comparable.
- Google's API terms forbid circumventing its limits. Creating free projects only to get more
  free quota may break them and get the projects restricted; use projects with billing, or
  projects that exist for their own reasons.
- Use S3, R2 or GCS storage. On a free host the local disk is wiped on every restart or sleep,
  and the upload and its saved parts go with it.

### Before relying on a real bucket
The automated tests run against Moto (an S3 emulator) and fake-gcs-server (a GCS emulator), so
they prove the app's handling, not a provider's behaviour. Neither emulator enforces
permissions or implements soft delete. With the real bucket and the restricted key:
1. `python -m app.cli storage check` prints `read/write: ok` and `anonymous read: private`.
2. Upload a PDF over 8 MB (multipart) and one under; both reach "ready".
3. Delete one; the object disappears from the bucket.
4. `python -m app.cli storage orphans` lists nothing unexpected.
5. Confirm the lifecycle rule (and, on B2, hidden-file deletion) shows in the provider's console.
6. On GCS: `storage check` also shows `soft delete: 0 days` (or the window you chose); after
   step 3, `gcloud storage ls --soft-deleted gs://BUCKET/**` lists nothing when it is 0.
