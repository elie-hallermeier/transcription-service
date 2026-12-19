from collections.abc import Iterator
from pathlib import Path

import pytest
from faster_whisper.transcribe import Segment as WhisperSegment
from faster_whisper.transcribe import TranscriptionInfo

from transcription_service import transcription
from transcription_service.transcription import Transcriber, Transcript, TranscriptSegment


def whisper_segment(start: float, end: float, text: str) -> WhisperSegment:
    return WhisperSegment(
        id=1,
        seek=0,
        start=start,
        end=end,
        text=text,
        tokens=[],
        avg_logprob=-0.2,
        compression_ratio=1.5,
        no_speech_prob=0.01,
        words=None,
        temperature=0.0,
    )


class FakeWhisperModel:
    def __init__(self, segments: list[WhisperSegment], info: TranscriptionInfo) -> None:
        self.segments = segments
        self.info = info

    def transcribe(
        self, audio: str, **options: object
    ) -> tuple[Iterator[WhisperSegment], TranscriptionInfo]:
        return iter(self.segments), self.info


def transcriber_returning(
    monkeypatch: pytest.MonkeyPatch,
    segments: list[WhisperSegment],
    duration: float = 10.0,
    language: str = "en",
) -> Transcriber:
    info = TranscriptionInfo(
        language=language,
        language_probability=0.99,
        duration=duration,
        duration_after_vad=duration,
        all_language_probs=None,
        transcription_options=None,
        vad_options=None,
    )
    fake_model = FakeWhisperModel(segments, info)
    monkeypatch.setattr(transcription, "WhisperModel", lambda *args, **kwargs: fake_model)
    return Transcriber("any/model", "any-revision", cpu_threads=1)


def test_transcribe_returns_language_duration_and_trimmed_segments(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    transcriber = transcriber_returning(
        monkeypatch,
        [whisper_segment(0.0, 2.5, " Bonjour."), whisper_segment(2.5, 6.0, " Comment ça va ?")],
        duration=7.0,
        language="fr",
    )

    transcript = transcriber.transcribe(Path("talk.mp4"), on_progress=lambda progress: None)

    assert transcript == Transcript(
        language="fr",
        duration_seconds=7.0,
        text="Bonjour. Comment ça va ?",
        segments=[
            TranscriptSegment(start=0.0, end=2.5, text="Bonjour."),
            TranscriptSegment(start=2.5, end=6.0, text="Comment ça va ?"),
        ],
    )


@pytest.mark.parametrize(
    ("segment_texts", "expected_text"),
    [([" Hello.", " World."], "Hello. World."), (["你好。", "世界。"], "你好。世界。")],
    ids=["spaced", "unspaced"],
)
def test_transcript_text_keeps_the_spacing_the_model_produced(
    monkeypatch: pytest.MonkeyPatch, segment_texts: list[str], expected_text: str
) -> None:
    segments = [
        whisper_segment(float(index), float(index + 1), text)
        for index, text in enumerate(segment_texts)
    ]
    transcriber = transcriber_returning(monkeypatch, segments)

    transcript = transcriber.transcribe(Path("talk.mp4"), on_progress=lambda progress: None)

    assert transcript.text == expected_text


@pytest.mark.parametrize(
    ("segment_ends", "expected_progress"),
    [([2.5, 5.0], [0.25, 0.5]), ([10.02], [1.0])],
    ids=["share-of-duration", "capped"],
)
def test_transcribe_reports_progress_after_each_segment(
    monkeypatch: pytest.MonkeyPatch, segment_ends: list[float], expected_progress: list[float]
) -> None:
    segments = [whisper_segment(0.0, end, " Words.") for end in segment_ends]
    transcriber = transcriber_returning(monkeypatch, segments, duration=10.0)
    reported_progress: list[float] = []

    transcriber.transcribe(Path("talk.mp4"), on_progress=reported_progress.append)

    assert reported_progress == expected_progress


def test_transcribe_returns_an_empty_transcript_when_nothing_is_said(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    transcriber = transcriber_returning(monkeypatch, [], duration=5.0)
    reported_progress: list[float] = []

    transcript = transcriber.transcribe(Path("silence.wav"), on_progress=reported_progress.append)

    assert transcript.text == ""
    assert transcript.segments == []
    assert reported_progress == []
