from collections.abc import Callable
from pathlib import Path

from faster_whisper import WhisperModel
from pydantic import BaseModel


class TranscriptSegment(BaseModel):
    start: float
    end: float
    text: str


class Transcript(BaseModel):
    language: str
    duration_seconds: float
    text: str
    segments: list[TranscriptSegment]


class Transcriber:
    def __init__(self, model_id: str, model_revision: str, cpu_threads: int) -> None:
        self._model = WhisperModel(
            model_id,
            revision=model_revision,
            device="cpu",
            compute_type="int8",
            cpu_threads=cpu_threads,
        )

    def transcribe(self, media_path: Path, on_progress: Callable[[float], None]) -> Transcript:
        whisper_segments, info = self._model.transcribe(
            str(media_path), beam_size=5, vad_filter=True
        )
        segments = []
        texts_with_original_spacing = []
        for whisper_segment in whisper_segments:
            segments.append(
                TranscriptSegment(
                    start=whisper_segment.start,
                    end=whisper_segment.end,
                    text=whisper_segment.text.strip(),
                )
            )
            texts_with_original_spacing.append(whisper_segment.text)
            on_progress(min(whisper_segment.end / info.duration, 1.0))
        return Transcript(
            language=info.language,
            duration_seconds=info.duration,
            text="".join(texts_with_original_spacing).strip(),
            segments=segments,
        )
