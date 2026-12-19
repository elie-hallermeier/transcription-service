from transcription_service.transcription import Transcript


def to_txt(transcript: Transcript) -> str:
    return "".join(f"{segment.text}\n" for segment in transcript.segments)


def to_srt(transcript: Transcript) -> str:
    return "".join(
        f"{number}\n"
        f"{_srt_timestamp(segment.start)} --> {_srt_timestamp(segment.end)}\n"
        f"{segment.text}\n\n"
        for number, segment in enumerate(transcript.segments, start=1)
    )


def _srt_timestamp(seconds: float) -> str:
    total_milliseconds = round(seconds * 1000)
    hours, remainder = divmod(total_milliseconds, 3_600_000)
    minutes, remainder = divmod(remainder, 60_000)
    whole_seconds, milliseconds = divmod(remainder, 1000)
    return f"{hours:02}:{minutes:02}:{whole_seconds:02},{milliseconds:03}"
