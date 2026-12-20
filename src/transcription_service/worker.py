import asyncio
import logging
import time
from pathlib import Path
from uuid import UUID

from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from transcription_service.config import Settings, configure_logging
from transcription_service.database import TranscriptionJob, open_database
from transcription_service.jobs import (
    MAX_ATTEMPTS,
    claim_next_job,
    complete_job,
    fail_job,
    fail_jobs_out_of_attempts,
    record_heartbeat,
)
from transcription_service.transcription import Transcriber

POLL_SECONDS = 1
HEARTBEAT_SECONDS = 1

logger = logging.getLogger(__name__)


async def process_next_job(
    sessions: async_sessionmaker[AsyncSession], transcriber: Transcriber, media_dir: Path
) -> bool:
    for job_id in await fail_jobs_out_of_attempts(sessions):
        logger.warning("Job %s failed after %d attempts", job_id, MAX_ATTEMPTS)
        await delete_media(media_dir, job_id)
    job = await claim_next_job(sessions)
    if job is None:
        return False
    await process_job(sessions, transcriber, media_dir, job)
    return True


async def process_job(
    sessions: async_sessionmaker[AsyncSession],
    transcriber: Transcriber,
    media_dir: Path,
    job: TranscriptionJob,
) -> None:
    logger.info("Job %s: attempt %d of %d started", job.id, job.attempts, MAX_ATTEMPTS)
    started_at = time.monotonic()
    latest_progress = 0.0

    def remember_progress(progress: float) -> None:
        nonlocal latest_progress
        latest_progress = progress

    transcription = asyncio.create_task(
        asyncio.to_thread(transcriber.transcribe, media_dir / str(job.id), remember_progress)
    )
    while True:
        done, _ = await asyncio.wait({transcription}, timeout=HEARTBEAT_SECONDS)
        if done:
            break
        try:
            await record_heartbeat(sessions, job, latest_progress)
        except (SQLAlchemyError, OSError) as error:
            # A database blip shouldn't throw away the transcription; the next tick tries again.
            logger.warning("Job %s: could not save progress: %s", job.id, error)

    try:
        transcript = transcription.result()
    except Exception:
        logger.exception("Job %s failed", job.id)
        applied = await fail_job(sessions, job, "The file could not be transcribed.")
    else:
        logger.info(
            "Job %s: transcribed %.1f s of audio in %.1f s, language %s",
            job.id,
            transcript.duration_seconds,
            time.monotonic() - started_at,
            transcript.language,
        )
        applied = await complete_job(sessions, job, transcript)

    if applied:
        await delete_media(media_dir, job.id)
    else:
        logger.warning("Job %s was taken over by another attempt; result discarded", job.id)


async def delete_media(media_dir: Path, job_id: UUID) -> None:
    await asyncio.to_thread((media_dir / str(job_id)).unlink, missing_ok=True)


async def run_worker(settings: Settings, transcriber: Transcriber) -> None:
    async with open_database(settings.database_url) as sessions:
        while True:
            if not await process_next_job(sessions, transcriber, settings.media_dir):
                await asyncio.sleep(POLL_SECONDS)


def main() -> None:
    settings = Settings()
    configure_logging(settings.log_level)
    logger.info(
        "Loading model %s (the first start downloads it, about 490 MB for the default model)",
        settings.model_id,
    )
    started_at = time.monotonic()
    transcriber = Transcriber(settings.model_id, settings.model_revision, settings.cpu_threads)
    logger.info("Model loaded in %.1f s; waiting for jobs", time.monotonic() - started_at)
    asyncio.run(run_worker(settings, transcriber))


if __name__ == "__main__":
    main()
