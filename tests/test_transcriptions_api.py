import io
import logging
import wave
from collections.abc import AsyncIterator, Callable
from pathlib import Path
from uuid import UUID, uuid4

import httpx
import pytest
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from transcription_service.jobs import claim_next_job, complete_job, create_job, fail_job
from transcription_service.transcript_formats import to_srt, to_txt
from transcription_service.transcription import Transcript, TranscriptSegment

TRANSCRIPT = Transcript(
    language="en",
    duration_seconds=4.0,
    text="Hello there. General Kenobi.",
    segments=[
        TranscriptSegment(start=0.0, end=2.0, text="Hello there."),
        TranscriptSegment(start=2.0, end=4.0, text="General Kenobi."),
    ],
)


def silent_wav(seconds: int) -> bytes:
    wav_bytes = io.BytesIO()
    with wave.open(wav_bytes, "wb") as wav:
        wav.setnchannels(1)
        wav.setsampwidth(2)
        wav.setframerate(16000)
        wav.writeframes(bytes(32000 * seconds))
    return wav_bytes.getvalue()


async def completed_job(
    sessions: async_sessionmaker[AsyncSession], filename: str = "talk.mp4"
) -> UUID:
    job = await create_job(sessions, uuid4(), filename)
    claimed_job = await claim_next_job(sessions)
    assert claimed_job is not None
    await complete_job(sessions, claimed_job, TRANSCRIPT)
    return job.id


async def test_upload_queues_a_job_and_stores_the_file(
    client: httpx.AsyncClient, media_dir: Path
) -> None:
    response = await client.post("/api/transcriptions", files={"file": ("talk.wav", silent_wav(1))})

    assert response.status_code == 202
    job = response.json()
    assert (job["status"], job["filename"], job["progress"], job["error"], job["transcript"]) == (
        "queued",
        "talk.wav",
        0.0,
        None,
        None,
    )
    assert (media_dir / job["id"]).read_bytes() == silent_wav(1)
    assert (await client.get(f"/api/transcriptions/{job['id']}")).json() == job


async def test_upload_logs_the_queued_job_and_its_length(
    client: httpx.AsyncClient, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.INFO)

    response = await client.post("/api/transcriptions", files={"file": ("talk.wav", silent_wav(1))})

    assert f"Job {response.json()['id']} queued: 1.0 s of audio" in caplog.messages


async def test_upload_rejects_a_file_that_is_not_media(
    client: httpx.AsyncClient, media_dir: Path
) -> None:
    response = await client.post(
        "/api/transcriptions", files={"file": ("notes.txt", b"not media\n")}
    )

    assert (response.status_code, response.json()) == (
        415,
        {"detail": "The file is not a readable audio or video file."},
    )
    assert list(media_dir.iterdir()) == []


async def test_upload_rejects_a_recording_over_the_duration_limit(
    client_with_small_limits: httpx.AsyncClient, media_dir: Path
) -> None:
    response = await client_with_small_limits.post(
        "/api/transcriptions", files={"file": ("long.wav", silent_wav(2))}
    )

    assert response.status_code == 422
    assert response.json()["detail"].startswith("The recording is too long.")
    assert list(media_dir.iterdir()) == []


async def test_upload_keeps_no_file_when_the_job_cannot_be_saved(
    media_dir: Path, client_without_database: httpx.AsyncClient
) -> None:
    with pytest.raises(OSError):
        await client_without_database.post(
            "/api/transcriptions", files={"file": ("talk.wav", silent_wav(1))}
        )

    assert list(media_dir.iterdir()) == []


async def test_upload_drops_control_characters_from_the_filename(
    client: httpx.AsyncClient,
) -> None:
    # httpx would escape the NUL byte, so the multipart body is written by hand.
    body = (
        b'--boundary\r\nContent-Disposition: form-data; name="file"; filename="talk\x00.wav"'
        b"\r\n\r\n" + silent_wav(1) + b"\r\n--boundary--\r\n"
    )
    response = await client.post(
        "/api/transcriptions",
        content=body,
        headers={"Content-Type": "multipart/form-data; boundary=boundary"},
    )

    assert response.status_code == 202
    assert response.json()["filename"] == "talk.wav"


async def test_upload_over_the_size_limit_is_rejected(
    client_with_small_limits: httpx.AsyncClient, media_dir: Path
) -> None:
    response = await client_with_small_limits.post(
        "/api/transcriptions", files={"file": ("big.wav", silent_wav(4))}
    )

    assert response.status_code == 413
    assert list(media_dir.iterdir()) == []


async def test_upload_without_a_content_length_is_rejected(client: httpx.AsyncClient) -> None:
    async def chunks() -> AsyncIterator[bytes]:
        yield b"a body sent without its size"

    response = await client.post("/api/transcriptions", content=chunks())

    assert response.status_code == 411


async def test_completed_job_includes_its_transcript(
    client: httpx.AsyncClient, sessions: async_sessionmaker[AsyncSession]
) -> None:
    job_id = await completed_job(sessions)

    job = (await client.get(f"/api/transcriptions/{job_id}")).json()

    assert (job["status"], job["progress"]) == ("completed", 1.0)
    assert Transcript.model_validate(job["transcript"]) == TRANSCRIPT


@pytest.mark.parametrize("path", ["", "/transcript?format=txt"], ids=["job", "download"])
async def test_unknown_job_returns_404(client: httpx.AsyncClient, path: str) -> None:
    response = await client.get(f"/api/transcriptions/{uuid4()}{path}")

    assert (response.status_code, response.json()) == (404, {"detail": "Transcription not found."})


@pytest.mark.parametrize(("transcript_format", "render"), [("txt", to_txt), ("srt", to_srt)])
async def test_download_returns_the_transcript_as_an_attachment(
    client: httpx.AsyncClient,
    sessions: async_sessionmaker[AsyncSession],
    transcript_format: str,
    render: Callable[[Transcript], str],
) -> None:
    job_id = await completed_job(sessions)

    response = await client.get(
        f"/api/transcriptions/{job_id}/transcript", params={"format": transcript_format}
    )

    assert response.status_code == 200
    assert response.text == render(TRANSCRIPT)
    assert response.headers["content-disposition"] == (
        f"attachment; filename*=UTF-8''talk.{transcript_format}"
    )


async def test_download_keeps_a_non_ascii_name(
    client: httpx.AsyncClient, sessions: async_sessionmaker[AsyncSession]
) -> None:
    job_id = await completed_job(sessions, filename="réunion d'équipe.mp4")

    response = await client.get(
        f"/api/transcriptions/{job_id}/transcript", params={"format": "txt"}
    )

    assert response.headers["content-disposition"] == (
        "attachment; filename*=UTF-8''r%C3%A9union%20d%27%C3%A9quipe.txt"
    )


async def test_download_before_completion_returns_409(
    client: httpx.AsyncClient, sessions: async_sessionmaker[AsyncSession]
) -> None:
    job = await create_job(sessions, uuid4(), "talk.mp4")

    response = await client.get(
        f"/api/transcriptions/{job.id}/transcript", params={"format": "txt"}
    )

    assert (response.status_code, response.json()) == (
        409,
        {"detail": "The transcript will be available once the job is completed."},
    )


async def test_download_of_a_failed_job_returns_409(
    client: httpx.AsyncClient, sessions: async_sessionmaker[AsyncSession]
) -> None:
    await create_job(sessions, uuid4(), "talk.mp4")
    claimed_job = await claim_next_job(sessions)
    assert claimed_job is not None
    await fail_job(sessions, claimed_job, "The file could not be transcribed.")

    response = await client.get(
        f"/api/transcriptions/{claimed_job.id}/transcript", params={"format": "txt"}
    )

    assert (response.status_code, response.json()) == (
        409,
        {"detail": "The job failed, so there is no transcript."},
    )
