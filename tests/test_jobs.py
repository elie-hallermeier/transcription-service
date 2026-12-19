import asyncio
from datetime import timedelta
from uuid import UUID, uuid4

from sqlalchemy import func, update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from transcription_service.database import TranscriptionJob
from transcription_service.jobs import (
    LEASE_SECONDS,
    MAX_ATTEMPTS,
    claim_next_job,
    complete_job,
    create_job,
    fail_job,
    fail_jobs_out_of_attempts,
    get_job,
    record_heartbeat,
)
from transcription_service.transcription import Transcript, TranscriptSegment

TRANSCRIPT = Transcript(
    language="zh",
    duration_seconds=2.0,
    text="你好。世界。",
    segments=[
        TranscriptSegment(start=0.0, end=1.0, text="你好。"),
        TranscriptSegment(start=1.0, end=2.0, text="世界。"),
    ],
)


async def expire_lease(sessions: async_sessionmaker[AsyncSession], job_id: UUID) -> None:
    async with sessions.begin() as session:
        await session.execute(
            update(TranscriptionJob)
            .where(TranscriptionJob.id == job_id)
            .values(lease_expires_at=func.now() - timedelta(seconds=1))
        )


async def test_created_job_is_queued_with_no_progress(
    sessions: async_sessionmaker[AsyncSession],
) -> None:
    job_id = uuid4()
    created = await create_job(sessions, job_id, "talk.mp4")

    stored = await get_job(sessions, job_id)

    assert stored is not None
    assert (stored.status, stored.filename, stored.progress, stored.attempts) == (
        "queued",
        "talk.mp4",
        0.0,
        0,
    )
    assert (stored.lease_expires_at, stored.error, stored.transcript) == (None, None, None)
    assert stored.created_at == created.created_at


async def test_claim_marks_the_job_processing_with_a_fresh_lease(
    sessions: async_sessionmaker[AsyncSession],
) -> None:
    created = await create_job(sessions, uuid4(), "talk.mp4")

    claimed = await claim_next_job(sessions)

    assert claimed is not None
    assert (claimed.id, claimed.status, claimed.attempts) == (created.id, "processing", 1)
    assert claimed.lease_expires_at is not None
    lease = claimed.lease_expires_at - created.created_at
    assert timedelta(seconds=LEASE_SECONDS) <= lease < timedelta(seconds=LEASE_SECONDS + 5)


async def test_claim_takes_the_oldest_waiting_job(
    sessions: async_sessionmaker[AsyncSession],
) -> None:
    older = await create_job(sessions, uuid4(), "first.mp4")
    newer = await create_job(sessions, uuid4(), "second.mp4")

    first_claim = await claim_next_job(sessions)
    second_claim = await claim_next_job(sessions)
    third_claim = await claim_next_job(sessions)

    assert first_claim is not None
    assert second_claim is not None
    assert (first_claim.id, second_claim.id, third_claim) == (older.id, newer.id, None)


async def test_concurrent_claims_never_return_the_same_job(
    sessions: async_sessionmaker[AsyncSession],
) -> None:
    job_ids = [(await create_job(sessions, uuid4(), "talk.mp4")).id for _ in range(10)]

    claimed = await asyncio.gather(*(claim_next_job(sessions) for _ in range(20)))

    assert sorted(job.id for job in claimed if job is not None) == sorted(job_ids)


async def test_expired_lease_is_reclaimed_as_a_new_attempt(
    sessions: async_sessionmaker[AsyncSession],
) -> None:
    created = await create_job(sessions, uuid4(), "talk.mp4")
    first_attempt = await claim_next_job(sessions)
    assert first_attempt is not None
    await record_heartbeat(sessions, first_attempt, 0.4)
    await expire_lease(sessions, created.id)

    second_attempt = await claim_next_job(sessions)

    assert second_attempt is not None
    assert (second_attempt.id, second_attempt.attempts, second_attempt.progress) == (
        created.id,
        2,
        0.0,
    )
    assert await claim_next_job(sessions) is None


async def test_heartbeat_extends_the_lease_and_saves_progress(
    sessions: async_sessionmaker[AsyncSession],
) -> None:
    created = await create_job(sessions, uuid4(), "talk.mp4")
    job = await claim_next_job(sessions)
    assert job is not None
    await expire_lease(sessions, created.id)

    assert await record_heartbeat(sessions, job, 0.5)

    assert await claim_next_job(sessions) is None
    stored = await get_job(sessions, created.id)
    assert stored is not None
    assert stored.progress == 0.5


async def test_complete_stores_the_transcript_and_full_progress(
    sessions: async_sessionmaker[AsyncSession],
) -> None:
    created = await create_job(sessions, uuid4(), "talk.mp4")
    job = await claim_next_job(sessions)
    assert job is not None

    assert await complete_job(sessions, job, TRANSCRIPT)

    stored = await get_job(sessions, created.id)
    assert stored is not None
    assert (stored.status, stored.progress, stored.error) == ("completed", 1.0, None)
    assert Transcript.model_validate(stored.transcript) == TRANSCRIPT


async def test_fail_stores_the_error(sessions: async_sessionmaker[AsyncSession]) -> None:
    created = await create_job(sessions, uuid4(), "talk.mp4")
    job = await claim_next_job(sessions)
    assert job is not None

    assert await fail_job(sessions, job, "The file has no audio track.")

    stored = await get_job(sessions, created.id)
    assert stored is not None
    assert (stored.status, stored.error, stored.transcript) == (
        "failed",
        "The file has no audio track.",
        None,
    )


async def test_writes_from_a_stale_attempt_are_ignored(
    sessions: async_sessionmaker[AsyncSession],
) -> None:
    created = await create_job(sessions, uuid4(), "talk.mp4")
    first_attempt = await claim_next_job(sessions)
    assert first_attempt is not None
    await expire_lease(sessions, created.id)
    await claim_next_job(sessions)

    assert not await record_heartbeat(sessions, first_attempt, 0.9)
    assert not await complete_job(sessions, first_attempt, TRANSCRIPT)
    assert not await fail_job(sessions, first_attempt, "Too late.")

    stored = await get_job(sessions, created.id)
    assert stored is not None
    assert (stored.status, stored.attempts, stored.progress, stored.transcript, stored.error) == (
        "processing",
        2,
        0.0,
        None,
        None,
    )


async def test_writes_to_a_finished_job_are_ignored(
    sessions: async_sessionmaker[AsyncSession],
) -> None:
    created = await create_job(sessions, uuid4(), "talk.mp4")
    job = await claim_next_job(sessions)
    assert job is not None
    await complete_job(sessions, job, TRANSCRIPT)

    assert not await record_heartbeat(sessions, job, 0.97)
    assert not await fail_job(sessions, job, "Too late.")

    assert await claim_next_job(sessions) is None
    stored = await get_job(sessions, created.id)
    assert stored is not None
    assert (stored.status, stored.progress, stored.error) == ("completed", 1.0, None)


async def test_job_out_of_attempts_is_failed_instead_of_reclaimed(
    sessions: async_sessionmaker[AsyncSession],
) -> None:
    created = await create_job(sessions, uuid4(), "talk.mp4")
    for _ in range(MAX_ATTEMPTS - 1):
        await claim_next_job(sessions)
        await expire_lease(sessions, created.id)
        assert await fail_jobs_out_of_attempts(sessions) == []
    last_attempt = await claim_next_job(sessions)
    assert last_attempt is not None
    assert last_attempt.attempts == MAX_ATTEMPTS
    assert await fail_jobs_out_of_attempts(sessions) == []

    await expire_lease(sessions, created.id)

    assert await claim_next_job(sessions) is None
    assert await fail_jobs_out_of_attempts(sessions) == [created.id]
    stored = await get_job(sessions, created.id)
    assert stored is not None
    assert (stored.status, stored.error) == ("failed", "Processing failed repeatedly.")
