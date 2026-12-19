from pathlib import Path

import av


class UnsupportedMediaError(Exception):
    pass


def read_audio_duration_seconds(media_path: Path) -> float | None:
    try:
        with av.open(str(media_path), metadata_errors="ignore") as container:
            if not container.streams.audio:
                raise UnsupportedMediaError("The file has no audio track.")
            duration = container.duration
    except av.FFmpegError as error:
        raise UnsupportedMediaError("The file is not a readable audio or video file.") from error
    if duration is None:
        return None
    return duration / av.time_base
