# Transcription Service

Upload an audio or video file and get back a timestamped transcript, from a web page or over
HTTP. Transcription runs on CPU with an open Whisper model from Hugging Face, so no GPU, API keys
or paid services are needed.

## Run it

You need Docker with Compose v2 and at least 6 GB of memory for Docker, on arm64 or x86_64. With
less, long recordings can fail with "Processing failed repeatedly".

```bash
docker compose up --build
```

Open http://localhost:8000 and drop a file onto the page. The first start downloads the model
(about 490 MB), so the first job waits for that. The worker log warns that there is no `HF_TOKEN`:
ignore it, the model is public. If port 8000 is taken, run
`API_PORT=8080 docker compose up --build`.

Or use the API (interactive docs at http://localhost:8000/docs):

```bash
curl -F file=@talk.mp4 http://localhost:8000/api/transcriptions                # returns the job id
curl http://localhost:8000/api/transcriptions/<id>                              # status, progress, transcript
curl "http://localhost:8000/api/transcriptions/<id>/transcript?format=srt"      # or format=txt
```

## How it works

```
browser or curl ──HTTP──> api ──job──> Postgres <──claim, progress, result── worker
                           │                                                   │
                           └──────── media volume (the uploaded file) ─────────┘
```

- **api** (FastAPI) checks the upload's content with PyAV (it needs an audio track, at most
  1 hour and 1 GiB), saves it to a shared volume and inserts a `queued` job.
- **worker** claims the oldest job with `SELECT … FOR UPDATE SKIP LOCKED` and transcribes it with
  [`Systran/faster-whisper-small`](https://huggingface.co/Systran/faster-whisper-small) (int8 on
  CPU, with voice activity detection so silence doesn't turn into invented text). It stores the
  transcript in the job row and deletes the upload.
- **Postgres** holds the jobs and is also the queue, so there is no broker to run. **migrate**
  applies the Alembic migrations before the others start.

The worker holds a 60-second lease on its job, renewed every second along with the progress. If
it dies, the lease expires and the job runs again, up to 3 attempts. The attempt number is checked
on every write, so a worker that stalled can't overwrite the one that took over. For more
throughput, add workers: `docker compose up --scale worker=2`.

Limits, model and CPU threads are environment variables (see
[`config.py`](src/transcription_service/config.py)), set in a `compose.override.yaml`.

## Tests and evaluation

```bash
docker compose run --rm --build tests
```

This runs the unit and integration tests against a fake model, in seconds. Remove their database
afterwards with `docker compose rm --stop --force test-db`.

Whisper's output can change with the CPU or a library update, so the evaluation doesn't compare
exact strings: it measures the word error rate (WER) on a small [golden set](evaluation/README.md)
and fails above 0.05. It covers nine LibriSpeech clips (measured WER 0.025), the same clips joined
into one 1.5-minute file to cross Whisper's 30-second windows (0.021), and 10 seconds of silence,
which must give an empty transcript. It and the end-to-end test run against the running stack:

```bash
docker compose up --build --wait
docker compose run --rm --build --no-deps -e API_URL=http://api:8000 tests python -m evaluation
docker compose run --rm --build --no-deps -e API_URL=http://api:8000 tests pytest tests/test_end_to_end.py
```

The recordings come from [LibriSpeech](https://www.openslr.org/12) (CC BY 4.0).

CI runs ruff, mypy and the tests on every push, then builds the stack on x86_64 and runs the
end-to-end test and the evaluation against it.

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
- Saving the transcript so far with each progress update, so it survives if the worker dies and
  the next attempt continues from there instead of starting over.
- GPU workers or a larger model where accuracy matters more than cost.
- Metrics and alerts: queue depth, job duration, failure rate.
- Push updates (server-sent events) instead of polling.
- Decoding untrusted media in a more isolated sandbox, since FFmpeg parses attacker-controlled
  input.
- A larger evaluation set (noisy, accented, other languages) tracked over time.
- Language override, translation, speaker labels and WebVTT, if users need them.
