from transcription_service.transcript_formats import to_srt, to_txt
from transcription_service.transcription import Transcript, TranscriptSegment

transcript = Transcript(
    language="en",
    duration_seconds=7.0,
    text="Hello there. How are you?",
    segments=[
        TranscriptSegment(start=0.0, end=2.5, text="Hello there."),
        TranscriptSegment(start=2.5, end=6.75, text="How are you?"),
    ],
)


def test_txt_puts_each_segment_on_its_own_line() -> None:
    assert to_txt(transcript) == "Hello there.\nHow are you?\n"


def test_srt_numbers_segments_with_their_start_and_end_times() -> None:
    assert to_srt(transcript) == (
        "1\n00:00:00,000 --> 00:00:02,500\nHello there.\n\n"
        "2\n00:00:02,500 --> 00:00:06,750\nHow are you?\n\n"
    )


def test_srt_timestamps_round_to_milliseconds_and_carry() -> None:
    long_talk = Transcript(
        language="en",
        duration_seconds=3726.0,
        text="Long talk.",
        segments=[TranscriptSegment(start=59.9996, end=3725.5004, text="Long talk.")],
    )

    assert to_srt(long_talk) == "1\n00:01:00,000 --> 01:02:05,500\nLong talk.\n\n"


def test_empty_transcript_gives_empty_txt_and_srt() -> None:
    silence = Transcript(language="en", duration_seconds=5.0, text="", segments=[])

    assert to_txt(silence) == ""
    assert to_srt(silence) == ""
