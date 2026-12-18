# Transcription Service

Upload an audio or video file and get back a timestamped transcript. Transcription runs on CPU
with an open Whisper model from Hugging Face; no GPU, API keys or paid services are needed.

> **Status:** work in progress, built in steps. This step provides the project foundation: a
> FastAPI service with a database health check, running in Docker with Postgres.

## Prerequisites

- Docker with Compose v2 (Docker Desktop, or Docker Engine with the compose plugin)
- At least 4 GB of memory available to Docker

Works on both arm64 (e.g. Apple Silicon) and x86_64. No local Python installation is needed.

## Quick start

```bash
docker compose up --build
```

Then check the service:

```bash
curl http://localhost:8000/health
# {"status":"ok"}
```

Port 8000 taken? Choose another one with `API_PORT=8080 docker compose up --build`.

## Running the tests

The tests run in Docker against their own throwaway Postgres:

```bash
docker compose run --rm --build tests
```

Clean up afterwards (this also stops the test database):

```bash
docker compose --profile test down -v
```
