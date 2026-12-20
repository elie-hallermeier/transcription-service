import logging
from pathlib import Path
from typing import Literal

from pydantic_settings import BaseSettings


class Settings(BaseSettings):
    database_url: str
    model_id: str = "Systran/faster-whisper-small"
    model_revision: str = "536b0662742c02347bc0e980a01041f333bce120"
    cpu_threads: int = 4
    media_dir: Path = Path("/data/media")
    max_upload_bytes: int = 1024**3
    # The worker decodes the whole file at once: an hour of audio takes about 4 GB of memory.
    max_duration_seconds: int = 60 * 60
    log_level: Literal["DEBUG", "INFO", "WARNING", "ERROR"] = "INFO"


def configure_logging(log_level: str) -> None:
    logging.basicConfig(level=log_level, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    # At INFO, a line per request (the page polls every second) and the model's routine steps
    # would bury the job events, so these loggers only show warnings then.
    noisy_level = "WARNING" if log_level == "INFO" else log_level
    for noisy_logger in ("uvicorn.access", "faster_whisper"):
        logging.getLogger(noisy_logger).setLevel(noisy_level)
