import struct
import wave
from pathlib import Path

import av
import pytest

from transcription_service.media_probe import UnsupportedMediaError, read_audio_duration_seconds


def write_silent_wav(path: Path) -> None:
    with wave.open(str(path), "wb") as wav:
        wav.setnchannels(1)
        wav.setsampwidth(2)
        wav.setframerate(16000)
        wav.writeframes(bytes(32000))


def write_media(
    path: Path,
    container_format: str,
    audio_codec: str | None = None,
    video_codec: str | None = None,
    container_options: dict[str, str] | None = None,
) -> None:
    with av.open(
        str(path), "w", format=container_format, container_options=container_options
    ) as container:
        audio_stream = (
            container.add_stream(audio_codec, rate=16000, layout="mono") if audio_codec else None
        )
        video_stream = (
            container.add_stream(video_codec, rate=10, width=64, height=64, pix_fmt="yuv420p")
            if video_codec
            else None
        )
        if audio_stream is not None:
            silence = av.AudioFrame(format="s16", layout="mono", samples=16000)
            silence.planes[0].update(bytes(silence.planes[0].buffer_size))
            silence.sample_rate = 16000
            silence.pts = 0
            container.mux(audio_stream.encode(silence))
            container.mux(audio_stream.encode(None))
        if video_stream is not None:
            for frame_index in range(10):
                blank = av.VideoFrame(64, 64, "yuv420p")
                for plane in blank.planes:
                    plane.update(bytes(plane.buffer_size))
                blank.pts = frame_index
                container.mux(video_stream.encode(blank))
            container.mux(video_stream.encode(None))


def riff_chunk(chunk_id: bytes, data: bytes) -> bytes:
    return chunk_id + struct.pack("<I", len(data)) + data


def write_wav_with_latin1_title(path: Path) -> None:
    pcm_mono_16khz_16bit = struct.pack("<HHIIHH", 1, 1, 16000, 32000, 2, 16)
    title = "Café".encode("latin-1") + b"\x00\x00"
    one_second_of_silence = bytes(32000)
    path.write_bytes(
        riff_chunk(
            b"RIFF",
            b"WAVE"
            + riff_chunk(b"fmt ", pcm_mono_16khz_16bit)
            + riff_chunk(b"LIST", b"INFO" + riff_chunk(b"INAM", title))
            + riff_chunk(b"data", one_second_of_silence),
        )
    )


def test_probe_returns_the_duration_of_an_audio_file(tmp_path: Path) -> None:
    audio_path = tmp_path / "speech.wav"
    write_silent_wav(audio_path)

    assert read_audio_duration_seconds(audio_path) == 1.0


def test_probe_returns_the_duration_of_a_video_with_sound(tmp_path: Path) -> None:
    video_path = tmp_path / "recording.mp4"
    write_media(video_path, "mp4", audio_codec="aac", video_codec="libx264")

    assert read_audio_duration_seconds(video_path) == pytest.approx(1.0, abs=0.1)


def test_probe_measures_the_duration_when_the_header_has_none(tmp_path: Path) -> None:
    recording_path = tmp_path / "browser-recording.webm"
    write_media(recording_path, "webm", audio_codec="libopus", container_options={"live": "1"})

    assert read_audio_duration_seconds(recording_path) == pytest.approx(1.0, abs=0.1)


def test_probe_measures_the_duration_even_when_the_header_states_one(tmp_path: Path) -> None:
    mp3_path = tmp_path / "speech.mp3"
    write_media(mp3_path, "mp3", audio_codec="libmp3lame")
    mp3 = bytearray(mp3_path.read_bytes())
    # The Info header states the frame count; claim 3 frames, about 0.03 s.
    frame_count_at = mp3.index(b"Info") + 8
    mp3[frame_count_at : frame_count_at + 4] = (3).to_bytes(4, "big")
    mp3_path.write_bytes(mp3)

    assert read_audio_duration_seconds(mp3_path) == pytest.approx(1.0, abs=0.1)


def test_probe_accepts_metadata_that_is_not_utf8(tmp_path: Path) -> None:
    audio_path = tmp_path / "tagged.wav"
    write_wav_with_latin1_title(audio_path)

    assert read_audio_duration_seconds(audio_path) == 1.0


def test_probe_rejects_a_video_without_sound(tmp_path: Path) -> None:
    video_path = tmp_path / "screen-recording.mp4"
    write_media(video_path, "mp4", video_codec="libx264")

    with pytest.raises(UnsupportedMediaError, match="no audio track"):
        read_audio_duration_seconds(video_path)


@pytest.mark.parametrize("content", [b"", b"this is not a media file\n"], ids=["empty", "text"])
def test_probe_rejects_files_that_are_not_media(tmp_path: Path, content: bytes) -> None:
    upload_path = tmp_path / "upload"
    upload_path.write_bytes(content)

    with pytest.raises(UnsupportedMediaError, match="not a readable audio or video file"):
        read_audio_duration_seconds(upload_path)
