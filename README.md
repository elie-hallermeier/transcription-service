# Transcription Service

Upload an audio or video file and get back a timestamped transcript. Transcription runs on CPU
with an open Whisper model from Hugging Face, so no GPU, API keys or paid services are needed.

> **Status:** work in progress, built in steps. So far: a FastAPI service with a database health
> check, running in Docker with Postgres, the transcription engine (media validation, Whisper
> transcription on CPU, TXT and SRT output), and transcription jobs stored in Postgres, which also
> serves as the job queue. Database migrations run automatically on start. The upload API, the
> worker and the web page come in later steps.

## Prerequisites

- Docker with Compose v2 (Docker Desktop, or Docker Engine with the Compose plugin)
- At least 4 GB of memory available to Docker
- An arm64 (e.g. Apple Silicon) or x86_64 machine; no local Python installation is needed

## Quick start

```bash
docker compose up --build
```

Then, in another terminal:

```bash
curl http://localhost:8000/health
```

It returns `{"status":"ok"}` once the service can reach its database.

## Running the tests

```bash
docker compose run --rm --build tests
```

`--build` makes sure the tests run against the current code. The tests start their own throwaway
Postgres. Remove it afterwards with:

```bash
docker compose --profile test down
```

## Troubleshooting

**Port 8000 is already in use.** Publish the API on another port:

```bash
API_PORT=8080 docker compose up --build
```
