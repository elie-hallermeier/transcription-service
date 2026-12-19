from pydantic_settings import BaseSettings


class Settings(BaseSettings):
    database_url: str
    model_id: str = "Systran/faster-whisper-small"
    model_revision: str = "536b0662742c02347bc0e980a01041f333bce120"
    cpu_threads: int = 4
