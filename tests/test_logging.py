import logging

import pytest

from transcription_service.config import configure_logging


def test_info_logging_leaves_out_each_request_and_the_model_steps(
    caplog: pytest.LogCaptureFixture,
) -> None:
    caplog.set_level(logging.INFO)

    configure_logging("INFO")
    logging.getLogger("uvicorn.access").info('"GET /api/transcriptions/1 HTTP/1.1" 200')
    logging.getLogger("faster_whisper").info("VAD filter removed 00:00.208 of audio")

    assert caplog.messages == []


def test_debug_logging_shows_each_request(caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level(logging.DEBUG)

    configure_logging("DEBUG")
    logging.getLogger("uvicorn.access").info('"GET /health HTTP/1.1" 200')

    assert caplog.messages == ['"GET /health HTTP/1.1" 200']
