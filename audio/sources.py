"""Audio source discovery and selection: system mix or one process tree."""

from __future__ import annotations

import time
import wave
from dataclasses import dataclass
from pathlib import Path
from typing import Any

SYSTEM_KIND = "system"
APPLICATION_KIND = "application"


@dataclass(frozen=True)
class AudioSource:
    kind: str
    label: str
    pid: int | None
    executable_path: str | None
    active: bool


def discover_sources() -> list[AudioSource]:
    """List the system output plus every application exposing an audio session."""

    import capture_system_or_process_audio as cspa

    catalog = cspa.discover(active_only=False)
    sources = [AudioSource(SYSTEM_KIND, "全部声音（系统默认输出）", None, None, True)]
    seen_pids: set[int] = set()
    for app in catalog.applications:
        pid = app.pid
        if pid is None or pid in seen_pids:
            continue
        seen_pids.add(pid)
        sources.append(
            AudioSource(
                APPLICATION_KIND,
                str(app.name or "(未命名)"),
                pid,
                app.executable_path,
                bool(app.active_audio),
            )
        )
    return sources


def format_source(source: AudioSource) -> str:
    kind_label = "系统" if source.kind == SYSTEM_KIND else "软件"
    state = "有声" if source.active else "待机"
    pid_text = str(source.pid) if source.pid is not None else "-"
    exe_text = source.executable_path or "-"
    return f"{kind_label} | {state} | pid={pid_text:>6} | {exe_text} | {source.label}"


def build_capture_target(kind: str, pid: int | None, name: str | None) -> Any:
    """Build one capture target; process-tree capture needs Windows 10 20348+."""

    import capture_system_or_process_audio as cspa

    if kind == SYSTEM_KIND:
        return cspa.default_output()
    if kind == APPLICATION_KIND and pid is not None:
        return cspa.process(int(pid), scope="tree")
    if kind == APPLICATION_KIND and name:
        return cspa.find_app(name)
    raise ValueError("指定软件采集需要提供 --pid 或 --name")


def record_source_wav(
    target: Any,
    duration_seconds: float,
    output_path: Path,
    sample_rate: int = 16000,
    channels: int = 1,
) -> None:
    """Record one bounded WAV from the selected source using 16-bit PCM."""

    import capture_system_or_process_audio as cspa

    if duration_seconds <= 0:
        raise ValueError("录音时长必须大于 0 秒")

    converter = cspa.OutputConverter(
        rate=sample_rate,
        channels=channels,
        sample_format=cspa.SampleType.I16,
    )
    bytes_per_frame = channels * 2
    total_frames = int(sample_rate * duration_seconds)
    chunks: list[bytes] = []
    captured_frames = 0
    deadline = time.monotonic() + duration_seconds

    with cspa.capture(target, output_converter=converter, silence_on_idle=True) as stream:
        while time.monotonic() < deadline:
            outcome = stream.read(frames=1600, timeout_ms=200)
            for block in outcome.blocks:
                data = block.to_bytes()
                if data:
                    chunks.append(data)
                    captured_frames += len(data) // bytes_per_frame
            if captured_frames >= total_frames:
                break

    raw_audio = b"".join(chunks)[: total_frames * bytes_per_frame]
    raw_audio = raw_audio.ljust(total_frames * bytes_per_frame, b"\x00")
    output_path.parent.mkdir(parents=True, exist_ok=True)
    with wave.open(str(output_path), "wb") as wav_file:
        wav_file.setnchannels(channels)
        wav_file.setsampwidth(2)
        wav_file.setframerate(sample_rate)
        wav_file.writeframes(raw_audio)
