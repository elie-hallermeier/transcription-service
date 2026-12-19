# Transcription Service

Upload an audio or video file and get back a timestamped transcript. Transcription runs on CPU
with an open Whisper model from Hugging Face, so no GPU, API keys or paid services are needed.

> **Status:** work in progress, built in steps. So far: a web page and an HTTP API to upload a
> file, follow its progress and get the transcript as TXT or SRT, and a background worker that
> transcribes uploads with Whisper on CPU. Jobs are stored in Postgres, which also serves as the
> job queue.

## Prerequisites

- Docker with Compose v2 (Docker Desktop, or Docker Engine with the Compose plugin)
- At least 4 GB of memory available to Docker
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

Upload a file (up to 1 GiB and 2 hours of audio):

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

## Running the tests

```bash
docker compose run --rm --build tests
```

`--build` makes sure the tests run against the current code. The tests start their own throwaway
Postgres. Remove it afterwards with:

```bash
docker compose --profile test down
```

The end-to-end test uploads a short English recording to the running stack and checks the
transcript produced by the real model. Start the stack, then run it:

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

## Troubleshooting

**Port 8000 is already in use.** Publish the API on another port:

```bash
API_PORT=8080 docker compose up --build
```

**A job stays `queued`.** The worker is still downloading the model on its first start, or isn't
running. Check `docker compose logs worker`.
