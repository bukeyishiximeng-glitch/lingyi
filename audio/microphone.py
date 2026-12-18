"""Open microphone streams at device-native formats and resample for ASR."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

import numpy as np


@dataclass(frozen=True)
class MicrophoneFormat:
    device_index: int
    device_name: str
    sample_rate: int
    channels: int
    frames_per_buffer: int


def open_microphone_stream(
    pyaudio_module: Any,
    audio: Any,
    device_index: int | None = None,
    *,
    block_ms: int = 30,
) -> tuple[Any, MicrophoneFormat]:
    """Open a mic at its native rate/channels instead of forcing 16 kHz."""

    if device_index is None:
        info = audio.get_default_input_device_info()
    else:
        info = audio.get_device_info_by_index(int(device_index))
    resolved_index = int(info.get("index", device_index or 0))
    device_name = str(info.get("name", "默认麦克风"))
    native_rate = int(round(float(info.get("defaultSampleRate", 48000))))
    if native_rate <= 0:
        raise RuntimeError(f"麦克风“{device_name}”没有有效的默认采样率")
    max_channels = int(info.get("maxInputChannels", 1) or 1)
    if max_channels < 1:
        raise RuntimeError(f"麦克风“{device_name}”没有输入声道")
    frames = max(1, int(native_rate * max(10, block_ms) / 1000))
    channel_options: list[int] = []
    for channels in (1, min(2, max_channels), max_channels):
        if channels > 0 and channels not in channel_options:
            channel_options.append(channels)
    errors: list[str] = []
    for channels in channel_options:
        try:
            stream = audio.open(
                format=pyaudio_module.paInt16,
                channels=channels,
                rate=native_rate,
                input=True,
                input_device_index=resolved_index,
                frames_per_buffer=frames,
            )
            return stream, MicrophoneFormat(
                device_index=resolved_index,
                device_name=device_name,
                sample_rate=native_rate,
                channels=channels,
                frames_per_buffer=frames,
            )
        except Exception as exc:
            errors.append(str(exc))
    detail = errors[0] if errors else "未知错误"
    raise RuntimeError(
        f"无法打开麦克风“{device_name}”（{native_rate} Hz）: {detail}"
    )


def resample_to_mono(
    raw_int16: bytes,
    channels: int,
    input_rate: int,
    target_rate: int = 16000,
) -> np.ndarray:
    """Convert interleaved PCM16 to mono float32 at the target sample rate."""

    channels = max(1, int(channels))
    input_rate = max(1, int(input_rate))
    if not raw_int16:
        return np.zeros(0, dtype=np.float32)
    usable = len(raw_int16) - (len(raw_int16) % (2 * channels))
    if usable <= 0:
        return np.zeros(0, dtype=np.float32)
    samples = np.frombuffer(
        raw_int16[:usable], dtype="<i2"
    ).astype(np.float32) / 32768.0
    if channels > 1:
        samples = samples.reshape(-1, channels).mean(axis=1)
    if input_rate == target_rate or samples.size <= 1:
        return samples.astype(np.float32, copy=False)
    target_length = max(
        1, int(round(samples.size * target_rate / input_rate))
    )
    source_x = np.linspace(0.0, 1.0, num=samples.size)
    target_x = np.linspace(0.0, 1.0, num=target_length)
    return np.interp(target_x, source_x, samples).astype(np.float32)


def signal_level(samples: np.ndarray) -> float:
    if samples.size == 0:
        return 0.0
    return float(np.sqrt(np.mean(samples.astype(np.float32) ** 2)))
