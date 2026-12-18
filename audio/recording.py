"""WAV recording and playback using a PyAudio-compatible backend."""

from __future__ import annotations

import wave
from dataclasses import dataclass
from pathlib import Path
import threading
from typing import Any


@dataclass(frozen=True)
class RecordingFormat:
    channels: int
    sample_rate: int
    sample_width: int


def choose_recording_format(device: dict[str, Any]) -> RecordingFormat:
    """Choose a conservative format supported by the selected input device."""

    max_channels = int(device.get("maxInputChannels", 0))
    sample_rate = int(float(device.get("defaultSampleRate", 0)))
    if max_channels < 1:
        raise ValueError("所选设备没有可用的输入声道")
    if sample_rate <= 0:
        raise ValueError("所选设备没有有效的默认采样率")
    return RecordingFormat(channels=min(max_channels, 2), sample_rate=sample_rate, sample_width=2)


def record_wav(
    audio_module: Any,
    audio: Any,
    device: dict[str, Any],
    duration_seconds: float,
    output_path: Path,
    frames_per_buffer: int = 1024,
) -> RecordingFormat:
    """Record one bounded WAV file and release the input stream afterwards."""

    if duration_seconds <= 0:
        raise ValueError("录音时长必须大于 0 秒")

    recording_format = choose_recording_format(device)
    total_frames = int(recording_format.sample_rate * duration_seconds)
    chunks: list[bytes] = []
    captured_frames = 0
    lock = threading.Lock()
    completed = threading.Event()
    bytes_per_frame = recording_format.channels * recording_format.sample_width

    def callback(
        in_data: bytes,
        frame_count: int,
        _time_info: Any,
        _status_flags: Any,
    ) -> tuple[None, int]:
        nonlocal captured_frames
        with lock:
            remaining = total_frames - captured_frames
            if remaining <= 0:
                completed.set()
                return None, audio_module.paComplete
            frames_to_keep = min(frame_count, remaining)
            chunks.append(in_data[: frames_to_keep * bytes_per_frame])
            captured_frames += frames_to_keep
            if captured_frames >= total_frames:
                completed.set()
                return None, audio_module.paComplete
        return None, audio_module.paContinue

    stream = audio.open(
        format=audio_module.paInt16,
        channels=recording_format.channels,
        rate=recording_format.sample_rate,
        input=True,
        input_device_index=int(device["index"]),
        frames_per_buffer=frames_per_buffer,
        stream_callback=callback,
    )
    try:
        stream.start_stream()
        # Callback mode avoids blocking forever when a WASAPI loopback device is silent.
        completed.wait(timeout=duration_seconds)
    finally:
        stream.stop_stream()
        stream.close()

    raw_audio = b"".join(chunks)
    expected_bytes = total_frames * bytes_per_frame
    raw_audio = raw_audio[:expected_bytes].ljust(expected_bytes, b"\x00")
    output_path.parent.mkdir(parents=True, exist_ok=True)
    with wave.open(str(output_path), "wb") as wav_file:
        wav_file.setnchannels(recording_format.channels)
        wav_file.setsampwidth(recording_format.sample_width)
        wav_file.setframerate(recording_format.sample_rate)
        wav_file.writeframes(raw_audio)

    return recording_format


def play_wav(audio_module: Any, audio: Any, input_path: Path, device_index: int | None = None) -> None:
    """Play a PCM WAV file through the selected output device."""

    with wave.open(str(input_path), "rb") as wav_file:
        stream = audio.open(
            format=audio.get_format_from_width(wav_file.getsampwidth()),
            channels=wav_file.getnchannels(),
            rate=wav_file.getframerate(),
            output=True,
            output_device_index=device_index,
            frames_per_buffer=1024,
        )
        try:
            while data := wav_file.readframes(1024):
                stream.write(data)
        finally:
            stream.stop_stream()
            stream.close()
