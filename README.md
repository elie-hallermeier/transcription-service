# Transcription Service

Upload an audio or video file and get back a timestamped transcript. Transcription runs on CPU
with an open Whisper model from Hugging Face, so no GPU, API keys or paid services are needed.

Use it from a web page or over HTTP. Jobs run in the background with visible progress, survive a
worker crash, and the transcript downloads as plain text or SRT subtitles.

## Prerequisites

- Docker with Compose v2 (Docker Desktop, or Docker Engine with the Compose plugin)
- At least 6 GB of memory available to Docker: the worker uses up to about 4 GB, on a one-hour
  recording
- An arm64 (e.g. Apple Silicon) or x86_64 machine; no local Python installation is needed

## Quick start

```bash
docker compose up --build
```

The first start downloads the Whisper model (about 490 MB) into a Docker volume; later starts
reuse it. The worker is ready once its log shows `waiting for jobs`:

```bash
docker compose logs -f worker
```

Then open http://localhost:8000 and drop an audio or video file onto the page. It shows the
progress, then the transcript with its timestamps, a copy button and TXT and SRT downloads.

Check the API in another terminal:

```bash
curl http://localhost:8000/health
```

It returns `{"status":"ok"}` once the service can reach its database.

## Using the API

Upload a file (up to 1 GiB and 1 hour of audio):

```bash
curl -F file=@talk.mp4 http://localhost:8000/api/transcriptions
```

The response is the new job, with its `id` and `status` `queued`. Follow its progress:

```bash
curl http://localhost:8000/api/transcriptions/<id>
```

The status moves from `queued` to `processing` to `completed` (or `failed`, with an `error`).
Once completed, the job includes the transcript. Download it as subtitles or plain text:

```bash
curl -o talk.srt "http://localhost:8000/api/transcriptions/<id>/transcript?format=srt"
```

```bash
curl -o talk.txt "http://localhost:8000/api/transcriptions/<id>/transcript?format=txt"
```

Interactive API docs are at http://localhost:8000/docs.

## Architecture

```
browser or curl ──HTTP──> api ──job──> Postgres <──claim, progress, result── worker
                           │                                                   │
                           └──────── media volume (the uploaded file) ─────────┘
```

Compose runs Postgres and three services built from one image:

- **migrate** applies the database migrations (Alembic) and exits.
- **api** (FastAPI) serves the web page and the HTTP API. An upload is rejected before it is read
  if its `Content-Length` is over the limit. The API then saves the file to the shared `media`
  volume, checks its content with PyAV (it must have an audio track and be at most 1 hour long),
  and inserts a `queued` job.
- **worker** takes the oldest queued job with `SELECT … FOR UPDATE SKIP LOCKED`, so several
  workers never take the same job. It transcribes in a background thread and saves the progress
  every second, which also renews its 60-second lease on the job. When it finishes, it stores the
  transcript as JSON in the job row and deletes the uploaded file.
- **db** is Postgres 17. It holds the jobs and is also the job queue, so there is no message
  broker to run.

If a worker dies, its lease expires and another worker (or the restarted one) takes the job
again, up to 3 attempts. Each attempt number is checked on every write, so a worker that stalled
past its lease can't overwrite the attempt that took over. An error in the transcription itself
fails the job at once, since retrying the same file gives the same error.

The model is [`Systran/faster-whisper-small`](https://huggingface.co/Systran/faster-whisper-small)
at a pinned revision, run by faster-whisper (CTranslate2) with int8 weights on CPU, beam size 5
and voice activity detection, which keeps Whisper from inventing text over silence. The language
is detected automatically. The model downloads into the `models` volume on the worker's first
start.

To run more jobs at once, add workers (each uses up to about 4 GB of memory):

```bash
docker compose up --build --scale worker=2
```

## Configuration

Settings are environment variables:

| Variable | Default | Used by | Meaning |
|---|---|---|---|
| `API_PORT` | `8000` | Compose | Port the API is published on |
| `MAX_UPLOAD_BYTES` | `1073741824` (1 GiB) | api | Largest accepted upload |
| `MAX_DURATION_SECONDS` | `3600` (1 hour) | api | Longest accepted recording |
| `MODEL_ID` | `Systran/faster-whisper-small` | worker | Hugging Face model, in CTranslate2 format |
| `MODEL_REVISION` | `536b0662742c02347bc0e980a01041f333bce120` | worker | Model commit to download |
| `CPU_THREADS` | `4` | worker | Threads for one transcription |
| `LOG_LEVEL` | `INFO` | api, worker | `DEBUG`, `INFO`, `WARNING` or `ERROR` |
| `DATABASE_URL` | set in `compose.yaml` | api, worker, migrate | Postgres connection |
| `MEDIA_DIR` | `/data/media` | api, worker | Where uploads wait for the worker |

`API_PORT` is read by Compose itself (`API_PORT=8080 docker compose up`). To change the others,
create a `compose.override.yaml` next to `compose.yaml`; Compose merges it in automatically:

```yaml
services:
  worker:
    environment:
      CPU_THREADS: 8
```

After the first start the worker needs no network. To run without one, set
`HF_HUB_OFFLINE: 1` on the worker the same way.

## Running the tests

```bash
docker compose run --rm --build tests
```

`--build` makes sure the tests run against the current code. The tests start their own throwaway
Postgres. Remove it afterwards with:

```bash
docker compose rm --stop --force test-db
```

The tests replace the model with a fake, so they run in seconds. The end-to-end test uploads a
short English recording to the running stack and checks the transcript produced by the real
model. Start the stack, then run it:

```bash
docker compose up --build --wait
```

```bash
docker compose run --rm --build --no-deps -e API_URL=http://api:8000 tests pytest tests/test_end_to_end.py
```

The recording is utterance 1272-128104-0000 of
[LibriSpeech](https://www.openslr.org/12) (CC BY 4.0).

The web page has no automated browser tests: the tests check that it is served and loads nothing
from other sites, and its behavior was checked by hand in a browser.

CI (GitHub Actions) runs ruff, mypy and the tests on every push and pull request. A second job
builds the stack on x86_64 and runs the end-to-end test and the evaluation against it.

## Evaluation

Whisper's output isn't fixed: it can change with the CPU, the model revision or a library update.
So instead of comparing exact strings, the evaluation measures the word error rate (WER) on a
small golden set and fails if it goes over a threshold. It runs against the running stack, so it
measures what users get:

```bash
docker compose run --rm --build --no-deps -e API_URL=http://api:8000 tests python -m evaluation
```

It covers three cases:

- **Clips**: nine LibriSpeech utterances with their reference transcripts, in
  [`evaluation/`](evaluation/README.md).
- **Long-form**: the same clips joined into one 1.5-minute file, which crosses Whisper's 30-second
  windows, where words get dropped or repeated.
- **Silence**: 10 seconds of silence, which must give an empty transcript instead of invented text.

Text is compared after lowercasing and removing punctuation. The measured WER is 0.025 for the
clips and 0.021 for the long-form case; the gate fails above 0.05 for either. The remaining errors
are rare words (Leighton heard as Layton, similes as symbolies), the book's own spelling (nomes
written as gnomes) and contractions (there is written as there's).

## Troubleshooting

**Port 8000 is already in use.** Publish the API on another port:

```bash
API_PORT=8080 docker compose up --build
```

**The worker log asks for an `HF_TOKEN`.** Ignore it: the model is public, and a token only
raises Hugging Face's download rate limits.

**A job stays `queued`.** The worker is still downloading the model on its first start, or isn't
running. Check `docker compose logs worker`.

**A job fails with "Processing failed repeatedly."** The worker died three times on that file,
most likely killed for lack of memory. The worker needs about 0.6 GB plus 55 MB per minute of
audio, so about 4 GB for an hour, and each extra worker needs as much again. Give Docker more
memory, or lower `MAX_DURATION_SECONDS`.

**A job fails with "The file could not be transcribed."** The file passed the upload check but
couldn't be decoded. The worker log has the details.

**Code changes don't show up.** Compose reuses the old image unless told to rebuild:
`docker compose up --build`.

## Assumptions and shortcuts

- **Trusted network, small load.** There is no authentication, HTTPS, rate limit or quota; a
  proxy in front would add them. Job ids are random UUIDs and no endpoint lists jobs, so only
  someone who has a job's id can read it. The expected load is a team, not public traffic: one
  API container, workers scaled by hand, and Postgres as the queue.
- **Media.** Anything FFmpeg can decode is accepted, checked by its content, not its extension.
  Only the first audio track is transcribed. The 1 GiB and 1-hour limits (both settings) keep one
  upload from filling the disk or running the worker out of memory: it decodes the whole file at
  once, so its memory grows with the length, to about 4 GB for an hour.
- **CPU and a small model.** Whisper small with int8 weights runs on any laptop without a GPU. On
  an Apple Silicon laptop it transcribes about 12 times faster than real time (175 s of speech in
  14 s), so an hour of audio takes about 5 minutes. A larger, more accurate model is one setting
  away (`MODEL_ID`) but much slower on CPU. Each worker transcribes one file at a time; more
  throughput means more workers.
- **Speech, not music.** Voice activity detection skips silence, but music or loud noise can
  still come out as wrong or invented text.
- **One language per file.** The language is detected once, from the first 30 seconds, so a file
  that switches language is transcribed as the first one. There is no language override,
  translation or speaker labels.
- **Timestamps per segment.** Each SRT cue is one Whisper segment, usually a sentence. Cues are
  not split into short subtitle lines, and there are no per-word timestamps.
- **Progress moves per segment.** It can stay at 0% for the first several seconds of a job. Clients
  poll the status every second instead of receiving pushed updates.
- **Crash recovery takes a minute.** If a worker dies mid-job, the job shows `processing` with
  its progress frozen until its 60-second lease expires, then starts over.
- **No cancel or delete.** A job runs to the end once uploaded. Uploaded files are deleted once
  processed; transcripts are kept forever.
- **Local storage.** Uploads wait on a Docker volume shared by the API and the workers, standing
  in for object storage, and Postgres runs as a single container without backups.
- **A page for one job.** The web page follows the current job only; with no accounts there is no
  history of past jobs. The copy button works on `localhost` or over HTTPS, as browsers require.
  The page has no automated browser tests; it was checked by hand.
- **A small golden set.** Nine clips of one speaker reading clean English catch regressions; they
  don't measure accuracy on noisy, accented or non-English audio.

## What production would add

- Authentication, with jobs owned by users and a history per user, HTTPS and rate limits.
- Object storage (e.g. S3) with uploads going straight to it, instead of a shared volume.
- Cancelling and deleting jobs, a retention policy and a sweep for orphaned files.
- Managed Postgres with backups.
- Transcribing in chunks, so memory stays flat and longer recordings fit.
- GPU workers or a larger model where accuracy matters more than cost.
- Metrics and alerts: queue depth, job duration, failure rate.
- Push updates (server-sent events) instead of polling.
- Decoding untrusted media in a more isolated sandbox, since FFmpeg parses attacker-controlled
  input.
- A larger evaluation set (noisy, accented, other languages) tracked over time.
- Language override, translation, speaker labels and WebVTT, if users need them.
