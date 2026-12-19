import subprocess
from uuid import uuid4

import pytest
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from transcription_service.database import TranscriptionJob


def test_migrations_match_the_models(migrated_database: None) -> None:
    result = subprocess.run(["alembic", "check"], capture_output=True, text=True)

    assert result.returncode == 0, result.stdout + result.stderr


async def test_database_rejects_an_unknown_status(
    sessions: async_sessionmaker[AsyncSession],
) -> None:
    with pytest.raises(IntegrityError, match="transcription_jobs_status_check"):
        async with sessions.begin() as session:
            session.add(TranscriptionJob(id=uuid4(), status="paused", filename="talk.mp4"))
