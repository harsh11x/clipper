# ClipForge

Turn long videos into ready-to-post short clips (TikTok / Reels / Shorts style).

You paste a link (or upload a file) and press **Generate**. ClipForge downloads, transcribes, finds highlights,
reframes to vertical while following the speaker, adds animated word-by-word captions and music from your own
library, tightens the edit, renders, and gives you a gallery of clips with a ZIP download.

**Status: all 7 milestones are done.** One job runs six stages:

```
ingest → transcribe → highlights → reframe → edit → render
```

---

## Stack

| Part | Tech |
|---|---|
| Web UI | Next.js 16, TypeScript, Tailwind CSS 4 |
| API | Python 3.12, FastAPI, SQLAlchemy 2 |
| Jobs | Celery + Redis (resumable stages, retries); on Vercel: a Vercel Daemon running the Celery worker + beat |
| Media | FFmpeg, yt-dlp, faster-whisper, OpenCV (Haar face tracking), Pillow (captions) |
| Metadata | Postgres (Docker, Vercel/Neon) / SQLite (local dev) |
| Storage | Local disk (`data/`); Vercel Blob when deployed on Vercel |

## How it works

```
Next.js (web) ──► FastAPI (api) ──► Redis ──► Celery worker (stages)
                      │
                      ├──► Postgres/SQLite  (jobs, stage runs, clips, music tracks)
                      └──► data/jobs/{id}/  (source.mp4, transcript.json, clips.json, clips/*.mp4, clips.zip)
                           data/music/      (your music library)
                           data/sfx/        (generated whoosh)

Browser ◄── SSE /api/jobs/{id}/events ◄── job state in DB (polled every 0.5 s by the API)
```

### The six stages

| Stage | What it does | Saves |
|---|---|---|
| `ingest` | Downloads the link with yt-dlp at 1080p max (best video up to 1080p, landscape or portrait, + best audio, merged to MP4) or accepts an upload (anything above 1080p is scaled down to the cap). Probes the source with ffprobe. | `source.mp4`, job resolution/fps/duration |
| `transcribe` | faster-whisper word-level transcript (16 kHz mono audio, VAD), one model per worker process. | `transcript.json` |
| `highlights` | Builds sentence units, makes sliding candidate windows (sentence-snapped, `min_clip_sec`–`max_clip_sec`), scores them: audio energy peaks + laugh-like burst heuristic, FFmpeg scene changes, and an optional Claude scoring pass (hook, emotion, humor, story, clarity, title, description, hashtags, mood). Without `ANTHROPIC_API_KEY` the heuristic score is used. Picks up to `num_clips` non-overlapping clips. | `clips.json`, `clips` rows |
| `reframe` | Samples frames from each clip with OpenCV and finds the largest face with a Haar cascade; saves a smooth normalized crop-center path per clip (falls back to center). | `reframe/{clip_id}.json` |
| `edit` | Cuts long pauses (> 0.9 s, keeps 0.14 s of air) and filler words ("um", "uh", …), adds punch-in zooms on jump cuts, places whoosh SFX. Safety limits stop it from over-cutting. | `edit/{clip_id}.json` |
| `render` | Per clip: crops to the chosen aspect ratio with the face-tracked pan, applies punch-in zooms (zoompan), joins the kept segments, burns word-by-word animated captions (Pillow, streamed as RGBA to FFmpeg), mixes speech (loudness-normalized) with a mood-matched library track ducked by a sidechain compressor and SFX, encodes H.264/AAC. Makes a thumbnail and a ZIP with MP4, JPG and caption text. | `clips/clip-NN.mp4`, `.jpg`, `clips.zip` |

- **One job = a list of stages.** A stage is active only when it is registered in `backend/app/pipeline/registry.py`.
  Adding a new stage module and importing it in `pipeline/stages.py` is enough to extend the pipeline.
- **Idempotent, resumable.** Each stage saves its status, progress, attempt count and output in `stage_runs`
  (unique per job + stage). A finished stage is skipped on retry and the next one is queued. Rendered clips are
  skipped if they already exist. A Celery beat task re-queues jobs left `running` for more than 15 minutes.
- **Retries.** Network-type errors (timeouts, rate limits, bot checks) retry up to 3 times with 5s / 10s / 20s
  backoff. Permanent errors (private video, unsafe link, no speech) fail at once with a clear message. One failed
  clip does not stop the others; the job completes with the clips that rendered and shows per-clip errors.
- **Leave and come back.** The job page loads a snapshot first, then listens to Server-Sent Events. If the stream
  fails 3 times it polls instead. Results appear in the gallery as each clip finishes. The landing page links to
  your last job.
- **Re-render without a new download.** `POST /api/jobs/{id}/reprocess` runs highlights, reframe, edit and render again for an existing job, with new options if you send them. It reuses the downloaded video and transcript when they exist, so it is fast. It also works as "retry" for a failed job. On the job page, a finished job shows a **Tune the result** panel (caption style, aspect ratio, number of clips, clip length, music on/off) and a failed job shows **Run this job again**.
- **1080p cap.** Downloads never pick a format above 1080p (`MAX_DOWNLOAD_HEIGHT`, default 1080; portrait 1080×1920 and landscape 1920×1080 are both allowed, 1440p/4K are not). Uploads above the cap are re-encoded down to it at ingest. All outputs are 1080p class or smaller.
- **Safety.** URL sanitizer accepts only http/https public hosts from supported video platforms (or a direct
  video file URL). It rejects IP literals, `localhost`, custom ports, credentials, control characters and look-alike
  domains. Uploads accept only video extensions and a size limit. Fixed-window Redis rate limits protect job
  creation and uploads. The rights-confirmation checkbox is required, checked by the API, and stored on the job.
- **Memory safety.** Downloads stream to disk. Whisper gets a 16 kHz mono WAV made by FFmpeg. Captions are drawn
  frame by frame and piped to FFmpeg (no image sequence on disk). Clips render one at a time. Each job has its own
  folder under `data/jobs/{id}/`.

### Captions

Eight presets (`caption_style`): `hormozi` (bold yellow active word, default), `pop` (word pops in),
`neon` (cyan glow), `minimal` (clean text on a dark pill), `karaoke` (color on the active word),
`boxed` (words in solid boxes), `outline` (big white meme text), `gradient` (gradient fill on the active word).
Text is chunked to 2–5 words, placed in the platform-safe band (about two thirds down the frame) and animated
per word. Captions follow the edited timeline, so they stay in sync after cuts. No libass build of FFmpeg is needed.

### Music library

Music only ever comes from your own library (`data/music` + the `music_tracks` table). Nothing is scraped or
downloaded from other platforms. The **Music library** page (`/library`) lists tracks, plays previews, and — with the
admin token — lets you add tracks (MP3, WAV, M4A, AAC, OGG, FLAC; set title, artist, mood, energy, BPM), change
mood/energy, or delete tracks. When the library is empty and `DEMO_MUSIC=true` (default), ClipForge synthesizes five
short demo tracks locally with numpy ("ClipForge demo") so the default flow has music out of the box; delete them
if you do not want them. Each clip gets a track matched to its mood and target energy, ducked under the speech,
looped for long clips and faded out at the end.

### Aspects and output

`aspect_ratio` selects the output size: `9:16` → 1080×1920 (default), `4:5` → 1080×1350, `1:1` → 1080×1080,
`16:9` → 1920×1080. Video is H.264 High, 30 fps, CRF 21 (`RENDER_CRF`), yuv420p + faststart, with a light
contrast/saturation polish. Audio is AAC 160 kbps stereo 48 kHz. The source video is never above 1080p: URLs are
capped in yt-dlp and uploads above the cap are scaled down at ingest.

## Project layout

```
clipper/
├── vercel.json                 # Vercel Services (frontend + backend) and the worker daemon
├── docker-compose.yml          # web, api, worker, beat, redis, postgres
├── .env.example
├── scripts/poll_job.py         # dev helper: submit a link, print live progress
├── data/                       # gitignored: jobs/, music/, sfx/, clipforge.db
├── backend/
│   ├── pyproject.toml          # API dependencies (Vercel) + worker extra + pytest config
│   ├── requirements.txt        # light API dependencies (Vercel FastAPI service)
│   ├── requirements-worker.txt # full worker dependencies (Docker image, local dev)
│   ├── Dockerfile
│   ├── app/
│   │   ├── main.py             # FastAPI app, /api/health, startup (DB, demo music, SFX)
│   │   ├── config.py  db.py  models.py  schemas.py
│   │   ├── api/jobs.py         # jobs, uploads, SSE, transcript, clips (Range), ZIP
│   │   ├── api/music.py        # music library (read public, changes need X-Admin-Token)
│   │   ├── core/               # security.py, ratelimit.py, media.py (ffprobe, audio, ffmpeg), storage.py (local disk / Vercel Blob)
│   │   ├── assets/             # haarcascade_frontalface_default.xml (OpenCV, Apache-2.0)
│   │   ├── workers/            # celery_app.py, tasks.py
│   │   └── pipeline/
│   │       ├── base.py  registry.py  runner.py  stages.py
│   │       ├── ingest/         # provider.py, ytdlp.py, upload.py, stage.py
│   │       ├── transcribe/     # transcriber.py (faster-whisper, word timestamps)
│   │       ├── highlights/     # selector.py (candidates, scoring, selection), signals.py (audio, scenes), llm.py, stage.py
│   │       ├── reframe/        # stage.py (face tracking -> crop path)
│   │       ├── edit/           # stage.py (pause/filler cuts, zoom + SFX cues)
│   │       └── render/         # captions.py, music.py, sfx.py, renderer.py, stage.py
│   └── tests/                  # test_security.py, test_highlights.py, test_captions.py, test_render_plan.py
└── frontend/
    └── src/
        ├── app/blob-upload/route.ts     # Vercel Blob client-upload token route (large uploads)
        ├── app/page.tsx                 # landing: link input, Generate, rights box, Advanced
        ├── app/jobs/[id]/page.tsx       # progress, results gallery, transcript
        ├── app/library/page.tsx         # music library + admin upload/edit/delete
        ├── components/                  # LinkForm, AdvancedDrawer, ProgressStepper, JobView, ResultsGallery,
        │                                # TranscriptPreview, LibraryView
        └── lib/                         # api.ts, types.ts, format.ts, lastJob.ts
```

## Run it

### Option A — Docker Compose (one command)

```bash
cp .env.example .env        # optional: add ANTHROPIC_API_KEY, change ADMIN_TOKEN
docker compose up --build
```

Open http://localhost:3000. API health: http://localhost:8000/api/health. Admin token defaults to `change-me`.
First transcription downloads the Whisper model into the data volume, so it takes a minute.

> The compose file and Dockerfiles are written but were not run on the build machine (Docker was not running there).
> The backend image installs FFmpeg, fontconfig, DejaVu fonts and libglib2.0 for OpenCV.

### Option B — Run natively (macOS, used for testing)

Prerequisites: Python 3.12 (via `uv`), Node 20+, FFmpeg, Redis.

```bash
# 1. Redis (skip if you already run one on 127.0.0.1:6379)
redis-server --port 6379 --bind 127.0.0.1 --save "" --appendonly no

# 2. Backend deps
cd backend
uv venv --python 3.12 .venv
uv pip install --python .venv/bin/python -r requirements-worker.txt
uv pip install --python .venv/bin/python pytest httpx

# 3. API (terminal 1)
CORS_ORIGINS="http://localhost:3100,http://127.0.0.1:3100,http://localhost:3000,http://127.0.0.1:3000" \
  .venv/bin/uvicorn app.main:app --host 127.0.0.1 --port 8000

# 4. Worker (terminal 2)
.venv/bin/celery -A app.workers.celery_app:celery_app worker --loglevel=INFO --pool=solo -Q clipforge

# 5. Beat, for stale-job recovery (terminal 3, optional)
.venv/bin/celery -A app.workers.celery_app:celery_app beat --loglevel=INFO -s /tmp/cf-beat-schedule

# 6. Web (terminal 4) — use port 3100 if something else holds 3000
cd ../frontend
npm install
npm run dev -- --hostname 127.0.0.1 --port 3100
```

Open http://127.0.0.1:3100. With Postgres instead of SQLite, set `DATABASE_URL` (see `.env.example`).
Restart the API and worker after backend code changes (no auto-reload).

### Option C — Deploy on Vercel (web + API + worker)

The root `vercel.json` deploys the whole stack in one Vercel project:

| Part | How it runs | What it does |
|---|---|---|
| `frontend` | Next.js service (`frontend/`), **public** on `/(.*)` | The UI. Every path except `/api/*` goes here. |
| `backend` | FastAPI service (`backend/`, entrypoint `app.main:app`), **public** on `/api/(.*)` | REST API at `/api/*` (Python function, up to 500 MB bundle). |
| `worker` | Vercel Daemon from `backend/Dockerfile` (production only, internal) | Celery worker with embedded beat: ingest, transcribe, highlights, reframe, edit, render. |

Routing and calls:

- The browser calls the API on the **same domain** (`/api/jobs`, `/api/music`, ...). The public `/api/(.*)` rewrite sends those requests to the `backend` service, so the FastAPI routes keep their `/api/...` paths unchanged.
- No service binding is needed: the Next.js server never calls the backend. All API calls come from browser code in `frontend/src/lib/api.ts`, where `NEXT_PUBLIC_API_BASE` is empty on Vercel, so URLs are relative to the page origin.
- `/blob-upload` is a Next.js route handler in the `frontend` service. It does not call the backend.
- `vercel dev` runs both services under one local URL and sends `/api/*` to `backend`; it does not run the `worker` daemon (run the Celery worker as in Option B or with Docker).

Functions and daemons do not share a disk, so files need Vercel Blob and metadata needs Postgres:

1. Push the project to GitHub, import it in Vercel, keep **Root Directory** at the repository root, and select the **Services** framework preset.
2. In the project's **Storage** tab add three Marketplace resources: **Neon** (Postgres, gives `DATABASE_URL`), **Upstash for Redis** (gives `REDIS_URL` or `KV_URL`) and **Vercel Blob** with **public** access. Tick *Add a read-write token env var* on the Blob store so `BLOB_READ_WRITE_TOKEN` is set for the API and the worker.
3. Set project environment variables: `ADMIN_TOKEN`, optionally `ANTHROPIC_API_KEY`, `WHISPER_MODEL` (`base` or `small` with 2 GiB), `CORS_ORIGINS` (optional; the UI calls the API on the same domain). Leave `NEXT_PUBLIC_API_BASE` **unset**.
4. Deploy to **Production** (daemons do not run in previews). Open the deployment URL and press **Generate**.

How it works on Vercel:

- Link jobs: the API saves the job in Postgres, queues it on Redis, and the worker daemon runs the six stages inside its Docker image (FFmpeg, Whisper and OpenCV live there). After every stage the worker saves the job files to Vercel Blob and the next stage loads what it needs.
- Uploaded videos and music go **from the browser straight to Vercel Blob** through `/blob-upload` (Vercel Functions reject bodies over 4.5 MB). The API receives only the blob URL (`POST /api/jobs/upload-blob`, `POST /api/music/blob`). The worker downloads the file for ingest.
- Clip videos, thumbnails, ZIPs, transcripts, source files and music previews are 307 redirects to the Blob URL. Blob serves byte ranges, so video seeking works. Music uploads through the API (small files) also go to Blob.
- Without `BLOB_READ_WRITE_TOKEN` (and `STORAGE_BACKEND=auto`) the backend uses the local disk exactly as before.
- `GET /api/health` shows `"remote_storage": true` when Blob storage is active.

Vercel limits to know:

- **Daemon quota.** The worker is a Vercel Daemon, production only. Hobby includes 5 Active CPU-hours and 420 GB-hours of provisioned memory per month for daemons; one 2 GiB instance running all month uses about 1460 GB-hours, so Vercel stops it before the month ends. Use Pro for a worker that runs all month (Pro also allows 4 GiB / 2 vCPUs via `resources.requests.memory` in `vercel.json`).
- **No persistent disk on the daemon.** After a restart the worker downloads the Whisper model again; `WHISPER_MODEL=base` is faster. Job files stay in Blob (Hobby: 1 GB storage, 10 GB transfer, 2,000 upload operations per month). Delete old jobs or use Pro for bigger budgets.
- **API duration.** Hobby functions run up to 300 s. Job creation returns at once; the job page uses SSE and falls back to polling when the stream closes.
- **Bundle size.** The Python function must stay under 500 MB uncompressed, so the API installs only the light packages in `backend/requirements.txt` / `pyproject.toml` (no OpenCV, Whisper, PyAV or yt-dlp). The worker image installs the full set from `requirements-worker.txt`. In the API process, `active_stages()` lists all six stages when the media packages are missing. If the build still reports a size error, enable the **Large Functions** beta in the project settings.
- **Uploads to the Blob store are public** (the store must be public). Anyone with a blob URL can read it.

## Environment

See `.env.example`. The important ones:

| Variable | Default | Notes |
|---|---|---|
| `DATABASE_URL` | empty → SQLite in `data/` | Compose sets Postgres; Vercel: Neon |
| `REDIS_URL` | empty → `redis://127.0.0.1:6379/0` | Broker and rate limiter; Vercel: Upstash (`KV_URL` also works). `rediss://` URLs get TLS checked automatically |
| `STORAGE_BACKEND` | `auto` | `auto` = Vercel Blob when `BLOB_READ_WRITE_TOKEN` is set, else local disk. `local` or `vercel` forces one |
| `BLOB_READ_WRITE_TOKEN` | empty | Vercel Blob token. Enables cloud storage and direct browser uploads |
| `BLOB_ACCESS` | `public` | Must match the Blob store access mode |
| `CORS_ORIGINS` | localhost:3000 / 127.0.0.1:3000 | Add your web port if different |
| `WHISPER_MODEL` | `small` | `base` is faster, `medium` is more accurate |
| `ANTHROPIC_API_KEY` | empty | Enables LLM highlight scoring + titles. Without it: heuristic scoring |
| `ANTHROPIC_MODEL` | `claude-sonnet-4-5` | Model for highlight scoring |
| `ADMIN_TOKEN` | `change-me` | Music library admin (header `X-Admin-Token`) |
| `DEMO_MUSIC` | `true` | Add generated demo tracks when the library is empty |
| `MUSIC_VOLUME` | `0.24` | Music bed level before ducking |
| `RENDER_CRF` / `RENDER_PRESET` | `21` / `veryfast` | H.264 quality / speed |
| `MAX_UPLOAD_MB` | `2048` | Upload size limit |
| `RATE_LIMIT_JOBS_PER_HOUR` | `20` | Per IP |
| `NEXT_PUBLIC_API_BASE` | native local dev: `http://127.0.0.1:8000`; otherwise empty (same domain) | Leave unset on Vercel and under `vercel dev`; set it only when the UI and API are on different origins |

## API

| Method | Path | What it does |
|---|---|---|
| `POST` | `/api/jobs` | `{url, rights_confirmed, options}` → 202 + job. Optional `Idempotency-Key` header. |
| `POST` | `/api/jobs/upload` | Multipart: `file`, `rights_confirmed`, `options` (JSON string) → 202 + job (max 4.5 MB on Vercel) |
| `POST` | `/api/jobs/upload-blob` | `{blob_url, filename, rights_confirmed, options}` → 202 + job (file already in Vercel Blob; used on Vercel for any size) |
| `GET` | `/api/jobs/{id}` | Job snapshot: status, progress, stages, clips |
| `GET` | `/api/jobs/{id}/events` | SSE stream (`event: job`), safe to reconnect |
| `GET` | `/api/jobs/{id}/clips` | Clip list with title, description, hashtags, mood, score, status |
| `GET` | `/api/jobs/{id}/clips/{clip_id}/video` | Clip MP4 (supports `Range`; `?download=1` = attachment) |
| `GET` | `/api/jobs/{id}/clips/{clip_id}/thumbnail` | Clip poster JPEG |
| `GET` | `/api/jobs/{id}/zip` | ZIP: `clip-NN.mp4`, `clip-NN.jpg`, `clip-NN.txt` (title, description, hashtags) |
| `GET` | `/api/jobs/{id}/transcript` | Word-level transcript JSON |
| `GET` | `/api/jobs/{id}/source` | Downloaded/uploaded source file |
| `GET` | `/api/music` | Music library (public) |
| `GET` | `/api/music/{track_id}/audio` | Track audio for preview |
| `POST` | `/api/music` | Add a track (admin). Multipart: `file`, `title`, `artist`, `mood`, `energy`, `bpm` (max 4.5 MB on Vercel) |
| `POST` | `/api/music/blob` | Add a track (admin) from a file already in Vercel Blob: `{blob_url, filename, title, artist, mood, energy, bpm}` |
| `PATCH` | `/api/music/{track_id}` | Change title/artist/mood/energy/bpm (admin) |
| `DELETE` | `/api/music/{track_id}` | Delete a track and its file (admin) |
| `GET` | `/api/health` | Status, active stages, Whisper model, LLM configured, demo music, `remote_storage` |

Options (all have good defaults): `caption_style` (`hormozi` default, plus `pop`, `neon`, `minimal`, `karaoke`,
`boxed`, `outline`, `gradient`), `min_clip_sec` 20 (10–60), `max_clip_sec` 60 (20–120, at least 5 s wider than min),
`num_clips` 8 (1–15), `music_enabled` true, `aspect_ratio` `9:16` (or `4:5`, `1:1`, `16:9`).

## What to test (full flow)

1. Start the processes above (Redis, API, worker, web) and open http://127.0.0.1:3100.
2. Press **Generate** without the rights box → red message appears, nothing is sent.
3. Paste a YouTube link (for example a 5–20 minute talk), tick the rights box, press **Generate** → the job page
   moves through **Downloading → Transcribing → Finding highlights → Reframing → Editing → Rendering** with live
   percentages. Clips appear in the gallery one by one as they finish.
4. When it finishes, play each clip in the gallery: vertical 1080×1920 (or your chosen aspect), word-by-word
   captions in your chosen style, jump cuts on pauses, punch-in zooms, a music bed under the voice, and a source
   range + score + mood + hashtags on each card.
5. **Download MP4** saves one clip. **Download all (ZIP)** gives all clips plus thumbnails and caption text.
   **Copy caption** copies title + description + hashtags.
6. Open http://127.0.0.1:3100/library: tracks list with play buttons. Open **Admin access**, enter the admin token
   (`change-me` by default), add an MP3/WAV with a mood/energy, edit a track's mood, delete a track. Generate a new
   job and check a clip's card shows the matched music title.
7. **Advanced** on the landing page: change caption style, aspect ratio, clip length, number of clips, music switch.
   Values are saved with the job and shown in the job header.
8. Error cases give clear messages: a private or removed video, a non-video link (e.g. `https://example.com/page`),
   an unsupported file type, a file with no audio, or a video with no speech.

Run backend tests: `cd backend && .venv/bin/python -m pytest -q` (security, highlight selector, caption renderer,
edit/reframe/render planning, audio signals, music/zoom/crop expressions).
Frontend checks: `cd frontend && npx tsc --noEmit && npm run lint && npm run build`.

## Milestones

| # | Scope | Status |
|---|---|---|
| 1 | Link or upload → download → transcript, live progress UI | Done |
| 2 | Highlight detection (LLM + audio energy + scene changes) and clip cutting | Done |
| 3 | Smart reframing with face tracking and center fallback (9:16, 4:5, 1:1, 16:9) | Done |
| 4 | Animated word-by-word captions, 8 style presets, safe zones | Done |
| 5 | Music library admin, auto-selection, sidechain ducking | Done |
| 6 | Pause and filler removal, jump cuts, punch-in zooms, whoosh SFX | Done |
| 7 | Results gallery, per-clip playback/download, ZIP, README, Docker | Done (Docker not run here) |

## Notes and limits

- **PyAV is pinned** to `av>=14,<17`. faster-whisper 1.2.1 calls `av.open(metadata_errors=...)`, which `av` 19 removed.
- **OpenCV is pinned** to 4.x (`opencv-python-headless>=4.10,<5`). OpenCV 5 removed `CascadeClassifier`.
- **Captions use Pillow, not libass.** The local Homebrew FFmpeg is built without libass, so captions are drawn
  in Python and overlaid by FFmpeg. This works with any FFmpeg build.
- **Music is generated locally for the demo tracks** with numpy; no files are downloaded. Add your own tracks on the
  Library page. Clips render without music when the library is empty and `DEMO_MUSIC=false`.
- **YouTube and yt-dlp.** yt-dlp works best with a JavaScript runtime (Deno, Node or Bun). The ingest code passes
  Node if it finds one. YouTube can still ask for a sign-in check (bot check) from some networks; the job then
  fails with a clear message and retries first.
- **Speaker labels** in the transcript are `null` (diarization is not included). Face tracking uses the frontal
  Haar cascade; when no face is found the crop stays centered. Profiles and fast motion are tracked with smoothing.
- **SFX** is a generated "whoosh" placed at jump cuts (max 4 per clip, 55% volume). Punch-in zoom is 1.12× for up
  to 2.8 s at the start of each cut section (max 3 per clip).
- **Long videos** (3 hours+): transcription is the main cost (faster-whisper on CPU). Scene detection is skipped
  above 2.5 hours. Rendering happens after only the selected clips are chosen, so memory stays bounded.
- **Temporary files** live in `data/jobs/{id}/tmp/{stage}/` and are deleted when the stage ends.
- **Older jobs** created before the highlight stage existed still open, but have no clips. Start a new job to get clips.
