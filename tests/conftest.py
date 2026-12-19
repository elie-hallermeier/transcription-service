import subprocess
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path

import httpx
import pytest
from fastapi import FastAPI
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from transcription_service.api import create_app
from transcription_service.config import Settings
from transcription_service.database import open_database


@asynccontextmanager
async def serve(app: FastAPI) -> AsyncIterator[httpx.AsyncClient]:
    async with app.router.lifespan_context(app):
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            yield client


@pytest.fixture
def media_dir(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    monkeypatch.setenv("MEDIA_DIR", str(tmp_path))
    return tmp_path


@pytest.fixture
async def client(migrated_database: None, media_dir: Path) -> AsyncIterator[httpx.AsyncClient]:
    async with serve(create_app()) as client:
        yield client


@pytest.fixture
async def client_with_small_limits(
    media_dir: Path, monkeypatch: pytest.MonkeyPatch
) -> AsyncIterator[httpx.AsyncClient]:
    monkeypatch.setenv("MAX_UPLOAD_BYTES", "100000")
    monkeypatch.setenv("MAX_DURATION_SECONDS", "1")
    async with serve(create_app()) as client:
        yield client


@pytest.fixture
async def client_without_database(
    monkeypatch: pytest.MonkeyPatch,
) -> AsyncIterator[httpx.AsyncClient]:
    monkeypatch.setenv(
        "DATABASE_URL", "postgresql+asyncpg://transcription:transcription@127.0.0.1:1/transcription"
    )
    async with serve(create_app()) as client:
        yield client


@pytest.fixture(scope="session")
def migrated_database() -> None:
    subprocess.run(["alembic", "upgrade", "head"], check=True)


@pytest.fixture
async def sessions(migrated_database: None) -> AsyncIterator[async_sessionmaker[AsyncSession]]:
    async with open_database(Settings().database_url) as sessions:
        async with sessions.begin() as session:
            await session.execute(text("TRUNCATE transcription_jobs"))
        yield sessions
