import asyncio
import logging
import shutil
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager
from datetime import datetime
from pathlib import Path
from typing import Annotated, BinaryIO, Literal, cast
from urllib.parse import quote
from uuid import UUID, uuid4

from fastapi import (
    APIRouter,
    Depends,
    FastAPI,
    HTTPException,
    Request,
    Response,
    UploadFile,
    status,
)
from fastapi.responses import FileResponse, JSONResponse, PlainTextResponse
from pydantic import BaseModel, ConfigDict
from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from transcription_service.config import Settings, configure_logging
from transcription_service.database import JobStatus, TranscriptionJob, open_database
from transcription_service.jobs import create_job, get_job
from transcription_service.media_probe import UnsupportedMediaError, read_audio_duration_seconds
from transcription_service.transcript_formats import to_srt, to_txt
from transcription_service.transcription import Transcript

logger = logging.getLogger(__name__)

PAGE_PATH = Path(__file__).parent / "static" / "index.html"

router = APIRouter()


class TranscriptionJobResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    status: JobStatus
    filename: str
    progress: float
    error: str | None
    created_at: datetime
    transcript: Transcript | None


def get_sessions(request: Request) -> async_sessionmaker[AsyncSession]:
    return cast(async_sessionmaker[AsyncSession], request.app.state.sessions)


def get_settings(request: Request) -> Settings:
    return cast(Settings, request.app.state.settings)


Sessions = Annotated[async_sessionmaker[AsyncSession], Depends(get_sessions)]
AppSettings = Annotated[Settings, Depends(get_settings)]


@router.get("/", include_in_schema=False)
async def home_page() -> FileResponse:
    # Browsers check for a newer page on every visit, so an upgrade shows up at once.
    return FileResponse(PAGE_PATH, headers={"Cache-Control": "no-cache"})


@router.get("/health")
async def health(sessions: Sessions) -> dict[str, str]:
    try:
        async with sessions() as session:
            await session.execute(text("SELECT 1"))
    except (SQLAlchemyError, OSError) as error:
        logger.warning("Database health check failed: %s", error)
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, "Database unavailable") from error
    logger.info("Health check passed")
    return {"status": "ok"}


@router.post("/api/transcriptions", status_code=status.HTTP_202_ACCEPTED)
async def create_transcription(
    file: UploadFile, sessions: Sessions, settings: AppSettings
) -> TranscriptionJobResponse:
    job_id = uuid4()
    media_path = settings.media_dir / str(job_id)
    duration_seconds = await asyncio.to_thread(
        save_and_validate_upload, file.file, media_path, settings.max_duration_seconds
    )
    # Postgres can't store a NUL byte, and control characters don't belong in a download name.
    filename = "".join(character for character in file.filename or "" if character.isprintable())
    try:
        job = await create_job(sessions, job_id, filename)
    except Exception:
        await asyncio.to_thread(media_path.unlink)
        raise
    logger.info("Job %s queued: %.1f s of audio", job.id, duration_seconds)
    return TranscriptionJobResponse.model_validate(job)


@router.get("/api/transcriptions/{job_id}")
async def get_transcription(job_id: UUID, sessions: Sessions) -> TranscriptionJobResponse:
    job = await get_job_or_404(sessions, job_id)
    return TranscriptionJobResponse.model_validate(job)


@router.get("/api/transcriptions/{job_id}/transcript")
async def download_transcript(
    job_id: UUID, format: Literal["txt", "srt"], sessions: Sessions
) -> PlainTextResponse:
    job = await get_job_or_404(sessions, job_id)
    if job.status == JobStatus.FAILED:
        raise HTTPException(status.HTTP_409_CONFLICT, "The job failed, so there is no transcript.")
    if job.status != JobStatus.COMPLETED:
        raise HTTPException(
            status.HTTP_409_CONFLICT, "The transcript will be available once the job is completed."
        )
    transcript = Transcript.model_validate(job.transcript)
    content = to_txt(transcript) if format == "txt" else to_srt(transcript)
    download_name = f"{Path(job.filename).stem}.{format}"
    return PlainTextResponse(
        content,
        headers={"Content-Disposition": f"attachment; filename*=UTF-8''{quote(download_name)}"},
    )


async def get_job_or_404(
    sessions: async_sessionmaker[AsyncSession], job_id: UUID
) -> TranscriptionJob:
    job = await get_job(sessions, job_id)
    if job is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Transcription not found.")
    return job


def save_and_validate_upload(
    upload: BinaryIO, media_path: Path, max_duration_seconds: int
) -> float:
    with media_path.open("wb") as media_file:
        shutil.copyfileobj(upload, media_file)
    try:
        duration_seconds = read_audio_duration_seconds(media_path)
    except UnsupportedMediaError as error:
        media_path.unlink()
        raise HTTPException(status.HTTP_415_UNSUPPORTED_MEDIA_TYPE, str(error)) from error
    if duration_seconds > max_duration_seconds:
        media_path.unlink()
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT,
            f"The recording is too long. The limit is {max_duration_seconds // 60} minutes.",
        )
    return duration_seconds


def create_app() -> FastAPI:
    settings = Settings()
    configure_logging(settings.log_level)

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        async with open_database(settings.database_url) as sessions:
            app.state.sessions = sessions
            yield

    app = FastAPI(title="Transcription Service", lifespan=lifespan)
    app.state.settings = settings
    app.include_router(router)

    @app.middleware("http")
    async def check_upload_size(
        request: Request, call_next: Callable[[Request], Awaitable[Response]]
    ) -> Response:
        if request.method == "POST":
            content_length = request.headers.get("content-length")
            if content_length is None:
                return JSONResponse(
                    {"detail": "The request must state its size in a Content-Length header."},
                    status.HTTP_411_LENGTH_REQUIRED,
                )
            if int(content_length) > settings.max_upload_bytes:
                limit_mib = settings.max_upload_bytes // 1024**2
                return JSONResponse(
                    {"detail": f"The file is too large. The limit is {limit_mib} MiB."},
                    status.HTTP_413_CONTENT_TOO_LARGE,
                )
        return await call_next(request)

    return app
