import io
import json
import os
import re
import sys
import time
import wave
from pathlib import Path

import httpx
import jiwer
from faster_whisper import decode_audio

API_URL = os.environ["API_URL"]
GOLDEN_SET = Path(__file__).parent
SAMPLE_RATE = 16000
SILENCE_SECONDS = 10
# Measured: 0.025 for the clips and 0.021 for the long-form case (arm64). About double that
# leaves room for other CPUs and library patches while catching a real regression.
MAX_CLIPS_WER = 0.05
MAX_LONG_FORM_WER = 0.05


def main() -> None:
    references = json.loads((GOLDEN_SET / "references.json").read_text())
    clip_paths = [GOLDEN_SET / "clips" / f"{clip_id}.flac" for clip_id in references]
    failures = []
    with httpx.Client(base_url=API_URL, timeout=30) as client:
        hypotheses = []
        for clip_id, clip_path in zip(references, clip_paths, strict=True):
            hypotheses.append(transcribe(client, clip_path.name, clip_path.read_bytes()))
            print(f"{clip_id}: WER {word_error_rate([references[clip_id]], hypotheses[-1:]):.3f}")

        clips_wer = word_error_rate(list(references.values()), hypotheses)
        print(f"All clips: WER {clips_wer:.3f} (max {MAX_CLIPS_WER})")
        if clips_wer > MAX_CLIPS_WER:
            failures.append("clips")

        long_form = wav(b"".join(pcm(clip_path) for clip_path in clip_paths))
        long_form_wer = word_error_rate(
            [" ".join(references.values())], [transcribe(client, "long-form.wav", long_form)]
        )
        print(f"Long-form: WER {long_form_wer:.3f} (max {MAX_LONG_FORM_WER})")
        if long_form_wer > MAX_LONG_FORM_WER:
            failures.append("long-form")

        silence = wav(bytes(SILENCE_SECONDS * SAMPLE_RATE * 2))
        silence_text = transcribe(client, "silence.wav", silence)
        print(f"Silence: {silence_text!r} (must be empty)")
        if silence_text:
            failures.append("silence")

    if failures:
        sys.exit(f"Quality gate failed: {', '.join(failures)}")
    print("Quality gate passed")


def transcribe(client: httpx.Client, filename: str, media: bytes) -> str:
    upload = client.post("/api/transcriptions", files={"file": (filename, media)})
    upload.raise_for_status()
    job_url = f"/api/transcriptions/{upload.json()['id']}"
    for _ in range(600):
        job = client.get(job_url).json()
        if job["status"] == "completed":
            return str(job["transcript"]["text"])
        if job["status"] == "failed":
            sys.exit(f"{filename}: {job['error']}")
        time.sleep(1)
    sys.exit(f"{filename}: not transcribed within 10 minutes")


def word_error_rate(references: list[str], hypotheses: list[str]) -> float:
    normalized_references = [normalize(text) for text in references]
    normalized_hypotheses = [normalize(text) for text in hypotheses]
    return float(jiwer.wer(normalized_references, normalized_hypotheses))


def normalize(text: str) -> str:
    return re.sub(r"[^\w']+", " ", text.lower()).strip()


def pcm(clip_path: Path) -> bytes:
    return (decode_audio(str(clip_path)) * 32767).astype("int16").tobytes()


def wav(samples: bytes) -> bytes:
    buffer = io.BytesIO()
    with wave.open(buffer, "wb") as wav_file:
        wav_file.setnchannels(1)
        wav_file.setsampwidth(2)
        wav_file.setframerate(SAMPLE_RATE)
        wav_file.writeframes(samples)
    return buffer.getvalue()


main()
