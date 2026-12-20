import asyncio
import logging
import re
import threading
from collections.abc import Callable
from pathlib import Path
from uuid import uuid4

import pytest
from sqlalchemy.exc import InterfaceError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from transcription_service import jobs, worker
from transcription_service.database import TranscriptionJob
from transcription_service.jobs import MAX_ATTEMPTS, claim_next_job, create_job, get_job
from transcription_service.transcription import Transcript, TranscriptSegment
from transcription_service.worker import process_job, process_next_job

TRANSCRIPT = Transcript(
    language="en",
    duration_seconds=4.0,
    text="Hello there. General Kenobi.",
    segments=[
        TranscriptSegment(start=0.0, end=2.0, text="Hello there."),
        TranscriptSegment(start=2.0, end=4.0, text="General Kenobi."),
    ],
)


async def queue_job(
    sessions: async_sessionmaker[AsyncSession], media_dir: Path
) -> TranscriptionJob:
    job = await create_job(sessions, uuid4(), "talk.mp4")
    (media_dir / str(job.id)).write_bytes(b"media")
    return job


class FakeTranscriber:
    def __init__(self, result: Transcript | Exception) -> None:
        self.result = result
        self.media_paths: list[Path] = []

    def transcribe(self, media_path: Path, on_progress: Callable[[float], None]) -> Transcript:
        self.media_paths.append(media_path)
        if isinstance(self.result, Exception):
            raise self.result
        return self.result


class HalfwayTranscriber:
    def __init__(self) -> None:
        self.finish = threading.Event()

    def transcribe(self, media_path: Path, on_progress: Callable[[float], None]) -> Transcript:
        on_progress(0.5)
        self.finish.wait(timeout=5)
        return TRANSCRIPT


async def test_worker_completes_a_job_and_deletes_its_media(
    sessions: async_sessionmaker[AsyncSession], tmp_path: Path
) -> None:
    job = await queue_job(sessions, tmp_path)
    transcriber = FakeTranscriber(TRANSCRIPT)

    assert await process_next_job(sessions, transcriber, tmp_path)

    stored = await get_job(sessions, job.id)
    assert stored is not None
    assert (stored.status, stored.progress) == ("completed", 1.0)
    assert Transcript.model_validate(stored.transcript) == TRANSCRIPT
    assert transcriber.media_paths == [tmp_path / str(job.id)]
    assert not (tmp_path / str(job.id)).exists()


async def test_worker_logs_the_finished_job_with_its_language(
    sessions: async_sessionmaker[AsyncSession], tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.INFO)
    job = await queue_job(sessions, tmp_path)

    await process_next_job(sessions, FakeTranscriber(TRANSCRIPT), tmp_path)

    assert any(
        re.fullmatch(
            rf"Job {job.id}: transcribed 4\.0 s of audio in \d+\.\d s, language en", message
        )
        for message in caplog.messages
    )


async def test_worker_fails_a_job_it_cannot_transcribe(
    sessions: async_sessionmaker[AsyncSession], tmp_path: Path
) -> None:
    job = await queue_job(sessions, tmp_path)

    await process_next_job(
        sessions, FakeTranscriber(RuntimeError("decoder crashed at 00:41")), tmp_path
    )

    stored = await get_job(sessions, job.id)
    assert stored is not None
    assert (stored.status, stored.error) == ("failed", "The file could not be transcribed.")
    assert not (tmp_path / str(job.id)).exists()


async def test_progress_is_saved_while_transcribing(
    sessions: async_sessionmaker[AsyncSession], tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(worker, "HEARTBEAT_SECONDS", 0.01)
    job = await queue_job(sessions, tmp_path)
    transcriber = HalfwayTranscriber()
    processing = asyncio.create_task(process_next_job(sessions, transcriber, tmp_path))

    for _ in range(500):
        stored = await get_job(sessions, job.id)
        assert stored is not None
        if stored.progress == 0.5:
            break
        await asyncio.sleep(0.01)
    transcriber.finish.set()
    await processing

    assert stored.progress == 0.5


async def test_a_failed_heartbeat_does_not_stop_the_job(
    sessions: async_sessionmaker[AsyncSession], tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def lose_the_connection(*args: object) -> bool:
        raise InterfaceError("UPDATE transcription_jobs", None, Exception("connection is closed"))

    monkeypatch.setattr(worker, "HEARTBEAT_SECONDS", 0.01)
    monkeypatch.setattr(worker, "record_heartbeat", lose_the_connection)
    job = await queue_job(sessions, tmp_path)
    transcriber = HalfwayTranscriber()
    processing = asyncio.create_task(process_next_job(sessions, transcriber, tmp_path))
    await asyncio.sleep(0.1)
    transcriber.finish.set()
    await processing

    stored = await get_job(sessions, job.id)
    assert stored is not None
    assert stored.status == "completed"


async def test_a_job_taken_over_by_another_attempt_keeps_its_media(
    sessions: async_sessionmaker[AsyncSession], tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(jobs, "LEASE_SECONDS", -1)
    job = await queue_job(sessions, tmp_path)
    stalled_attempt = await claim_next_job(sessions)
    assert stalled_attempt is not None
    await claim_next_job(sessions)

    await process_job(sessions, FakeTranscriber(TRANSCRIPT), tmp_path, stalled_attempt)

    stored = await get_job(sessions, job.id)
    assert stored is not None
    assert (stored.status, stored.attempts, stored.transcript) == ("processing", 2, None)
    assert (tmp_path / str(job.id)).exists()


async def test_jobs_out_of_attempts_are_failed_and_their_media_deleted(
    sessions: async_sessionmaker[AsyncSession], tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(jobs, "LEASE_SECONDS", -1)
    job = await queue_job(sessions, tmp_path)
    for _ in range(MAX_ATTEMPTS):
        await claim_next_job(sessions)

    assert not await process_next_job(sessions, FakeTranscriber(TRANSCRIPT), tmp_path)

    stored = await get_job(sessions, job.id)
    assert stored is not None
    assert (stored.status, stored.error) == ("failed", "Processing failed repeatedly.")
    assert not (tmp_path / str(job.id)).exists()
