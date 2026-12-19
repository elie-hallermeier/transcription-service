import os
import time
from pathlib import Path

import httpx
import pytest

API_URL = os.environ.get("API_URL")
SPEECH = Path(__file__).parent / "data" / "librispeech-1272-128104-0000.flac"

pytestmark = pytest.mark.skipif(API_URL is None, reason="needs the running stack: set API_URL")


def test_uploaded_speech_is_transcribed_and_downloadable() -> None:
    with httpx.Client(base_url=API_URL, timeout=30) as client:
        upload = client.post(
            "/api/transcriptions",
            files={"file": ("speech.flac", SPEECH.read_bytes(), "audio/flac")},
        )
        assert upload.status_code == 202
        job_url = f"/api/transcriptions/{upload.json()['id']}"
        for _ in range(600):
            job = client.get(job_url).json()
            if job["status"] not in ("queued", "processing"):
                break
            time.sleep(1)

        assert job["status"] == "completed", job
        assert job["transcript"]["language"] == "en"
        assert "apostle of the middle classes" in job["transcript"]["text"].lower()
        subtitles = client.get(f"{job_url}/transcript", params={"format": "srt"})
        assert subtitles.status_code == 200
        assert subtitles.text.startswith("1\n00:00:0")
