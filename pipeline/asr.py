"""Fixed-file speech recognition using faster-whisper."""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path
from typing import Any


@dataclass(frozen=True)
class TranscriptSegment:
    start: float
    end: float
    text: str


@dataclass(frozen=True)
class TranscriptionResult:
    language: str
    language_probability: float
    segments: tuple[TranscriptSegment, ...]


def configure_model_cache(model_dir: Path) -> None:
    """Keep Hugging Face caches under the project model directory."""

    model_dir.mkdir(parents=True, exist_ok=True)
    os.environ.setdefault("HF_HOME", str(model_dir / "huggingface"))
    os.environ.setdefault("HF_HUB_CACHE", str(model_dir / "huggingface" / "hub"))
    os.environ.setdefault("HUGGINGFACE_HUB_CACHE", str(model_dir / "huggingface" / "hub"))


def prepare_whisper_model(
    model_name: str,
    model_dir: Path,
    device: str = "cpu",
    compute_type: str = "int8",
) -> None:
    """Explicitly download a Whisper model into the D: drive model cache."""

    configure_model_cache(model_dir)
    from faster_whisper import WhisperModel

    WhisperModel(
        model_name,
        device=device,
        compute_type=compute_type,
        download_root=str(model_dir),
        local_files_only=False,
    )


def transcribe_file(
    audio_path: Path,
    model_name: str,
    model_dir: Path,
    source_language: str | None = None,
    device: str = "cpu",
    compute_type: str = "int8",
) -> TranscriptionResult:
    """Transcribe a local audio file without any network fallback."""

    if not audio_path.is_file():
        raise FileNotFoundError(f"找不到音频文件: {audio_path}")
    configure_model_cache(model_dir)
    from faster_whisper import WhisperModel

    model = WhisperModel(
        model_name,
        device=device,
        compute_type=compute_type,
        download_root=str(model_dir),
        local_files_only=True,
    )
    segments, info = model.transcribe(
        str(audio_path),
        language=source_language or None,
        beam_size=5,
        vad_filter=True,
        vad_parameters={"min_silence_duration_ms": 500},
        condition_on_previous_text=False,
    )
    cleaned = tuple(
        TranscriptSegment(float(segment.start), float(segment.end), segment.text.strip())
        for segment in segments
        if segment.text and segment.text.strip()
    )
    return TranscriptionResult(
        language=str(info.language),
        language_probability=float(info.language_probability),
        segments=cleaned,
    )
