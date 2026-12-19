from datetime import timedelta
from typing import Any
from uuid import UUID

from sqlalchemy import and_, func, or_, select, update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from transcription_service.database import JobStatus, TranscriptionJob
from transcription_service.transcription import Transcript

LEASE_SECONDS = 60
MAX_ATTEMPTS = 3


async def create_job(
    sessions: async_sessionmaker[AsyncSession], job_id: UUID, filename: str
) -> TranscriptionJob:
    job = TranscriptionJob(id=job_id, status=JobStatus.QUEUED, filename=filename)
    async with sessions.begin() as session:
        session.add(job)
    return job


async def get_job(
    sessions: async_sessionmaker[AsyncSession], job_id: UUID
) -> TranscriptionJob | None:
    async with sessions.begin() as session:
        return await session.get(TranscriptionJob, job_id)


async def claim_next_job(sessions: async_sessionmaker[AsyncSession]) -> TranscriptionJob | None:
    oldest_waiting_job_id = (
        select(TranscriptionJob.id)
        .where(
            or_(
                TranscriptionJob.status == JobStatus.QUEUED,
                and_(
                    TranscriptionJob.status == JobStatus.PROCESSING,
                    TranscriptionJob.lease_expires_at < func.now(),
                    TranscriptionJob.attempts < MAX_ATTEMPTS,
                ),
            )
        )
        .order_by(TranscriptionJob.created_at)
        .limit(1)
        .with_for_update(skip_locked=True)
        .scalar_subquery()
    )
    claim = (
        update(TranscriptionJob)
        .where(TranscriptionJob.id == oldest_waiting_job_id)
        .values(
            status=JobStatus.PROCESSING,
            attempts=TranscriptionJob.attempts + 1,
            progress=0.0,
            lease_expires_at=func.now() + timedelta(seconds=LEASE_SECONDS),
        )
        .returning(TranscriptionJob)
    )
    async with sessions.begin() as session:
        return await session.scalar(claim)


async def record_heartbeat(
    sessions: async_sessionmaker[AsyncSession], job: TranscriptionJob, progress: float
) -> bool:
    return await _update_if_still_claimed(
        sessions,
        job,
        progress=progress,
        lease_expires_at=func.now() + timedelta(seconds=LEASE_SECONDS),
    )


async def complete_job(
    sessions: async_sessionmaker[AsyncSession], job: TranscriptionJob, transcript: Transcript
) -> bool:
    return await _update_if_still_claimed(
        sessions,
        job,
        status=JobStatus.COMPLETED,
        progress=1.0,
        transcript=transcript.model_dump(),
    )


async def fail_job(
    sessions: async_sessionmaker[AsyncSession], job: TranscriptionJob, error: str
) -> bool:
    return await _update_if_still_claimed(sessions, job, status=JobStatus.FAILED, error=error)


async def fail_jobs_out_of_attempts(sessions: async_sessionmaker[AsyncSession]) -> list[UUID]:
    fail_abandoned_jobs = (
        update(TranscriptionJob)
        .where(
            TranscriptionJob.status == JobStatus.PROCESSING,
            TranscriptionJob.lease_expires_at < func.now(),
            TranscriptionJob.attempts >= MAX_ATTEMPTS,
        )
        .values(status=JobStatus.FAILED, error="Processing failed repeatedly.")
        .returning(TranscriptionJob.id)
    )
    async with sessions.begin() as session:
        return list(await session.scalars(fail_abandoned_jobs))


async def _update_if_still_claimed(
    sessions: async_sessionmaker[AsyncSession], job: TranscriptionJob, **values: Any
) -> bool:
    update_claimed_job = (
        update(TranscriptionJob)
        .where(
            TranscriptionJob.id == job.id,
            TranscriptionJob.attempts == job.attempts,
            TranscriptionJob.status == JobStatus.PROCESSING,
        )
        .values(**values)
        .returning(TranscriptionJob.id)
    )
    async with sessions.begin() as session:
        updated_job_id = await session.scalar(update_claimed_job)
    return updated_job_id is not None
