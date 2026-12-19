from pathlib import Path

import av


class UnsupportedMediaError(Exception):
    pass


def read_audio_duration_seconds(media_path: Path) -> float:
    try:
        with av.open(str(media_path), metadata_errors="ignore") as container:
            if not container.streams.audio:
                raise UnsupportedMediaError("The file has no audio track.")
            if container.duration is not None:
                return container.duration / av.time_base
            # The header states no duration (e.g. browser recordings): measure it from the packets.
            last_packet_end_seconds = 0.0
            for packet in container.demux(container.streams.audio[0]):
                if packet.pts is not None:
                    packet_end = packet.pts + (packet.duration or 0)
                    last_packet_end_seconds = float(packet_end * packet.time_base)
            return last_packet_end_seconds
    except av.FFmpegError as error:
        raise UnsupportedMediaError("The file is not a readable audio or video file.") from error
