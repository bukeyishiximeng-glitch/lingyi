"""Small, testable helpers for describing PortAudio devices."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Iterable


@dataclass(frozen=True)
class AudioDevice:
    index: int
    name: str
    host_api: str
    max_input_channels: int
    max_output_channels: int
    default_sample_rate: int
    is_loopback: bool


def to_audio_device(raw: dict[str, Any], host_api: str = "unknown") -> AudioDevice:
    """Convert PyAudio device metadata into the fields used by the CLI."""

    name = str(raw.get("name", "<unnamed>"))
    is_loopback = bool(raw.get("isLoopbackDevice", False)) or "loopback" in name.lower()
    return AudioDevice(
        index=int(raw["index"]),
        name=name,
        host_api=host_api,
        max_input_channels=int(raw.get("maxInputChannels", 0)),
        max_output_channels=int(raw.get("maxOutputChannels", 0)),
        default_sample_rate=int(float(raw.get("defaultSampleRate", 0))),
        is_loopback=is_loopback,
    )


def enumerate_devices(audio: Any) -> Iterable[AudioDevice]:
    """Yield all devices exposed by a PyAudio-compatible manager."""

    for raw in audio.get_device_info_generator():
        host_api_index = raw.get("hostApi")
        host_api = "unknown"
        if host_api_index is not None:
            host_api = str(audio.get_host_api_info_by_index(int(host_api_index)).get("name", host_api))
        yield to_audio_device(raw, host_api)


def format_device(device: AudioDevice) -> str:
    """Return one stable, human-readable device row."""

    direction = f"in={device.max_input_channels}, out={device.max_output_channels}"
    loopback = " loopback" if device.is_loopback else ""
    return (
        f"{device.index:>3} | {direction:<16} | {device.default_sample_rate:>6} Hz | "
        f"{device.host_api:<12} |{loopback:<9} | {device.name}"
    )
