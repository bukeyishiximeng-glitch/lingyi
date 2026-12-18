"""Identify existing virtual audio devices and their matching capture endpoints."""

from __future__ import annotations

import re
from typing import Iterable

from audio.devices import AudioDevice

VIRTUAL_KEYWORDS = (
    "virtual",
    "虚拟",
    "vb-audio",
    "cable input",
    "cable output",
    "voicemeeter",
)

# Halo is a third-party commercial driver and must never become our default route.
EXCLUDED_VIRTUAL_KEYWORDS = (
    "halo",
    "哈罗",
)


def is_virtual_device(name: str) -> bool:
    lowered = name.casefold()
    if any(keyword in lowered for keyword in EXCLUDED_VIRTUAL_KEYWORDS):
        return False
    return any(keyword in lowered for keyword in VIRTUAL_KEYWORDS)


def virtual_audio_availability(
    matched_inputs: dict[str, str], microphones: Iterable[str]
) -> tuple[bool, bool]:
    """Report a usable virtual pair and whether a standard VB-CABLE endpoint exists."""

    has_route = any(
        matched
        and "cable in 16ch" not in output.casefold()
        and is_virtual_device(output)
        and is_virtual_device(matched)
        for output, matched in matched_inputs.items()
    )
    has_vb_cable = any(
        "vb-audio virtual cable" in label.casefold()
        and label.casefold().startswith(
            ("cable input (", "cable output (", "cable in 16ch", "cable out 16ch")
        )
        for label in (*matched_inputs, *microphones)
    )
    return has_route, has_vb_cable


def virtual_device_priority(name: str) -> int:
    """Prefer the standard two-channel VB-CABLE output as the default."""

    lowered = name.casefold()
    if "cable input" in lowered and "16ch" not in lowered:
        return 0
    if "voicemeeter" in lowered and "input" in lowered:
        return 1
    if "cable in 16ch" in lowered:
        return 3
    return 2


def normalize_virtual_output_label(saved: str, available: Iterable[str]) -> str:
    """Move the unsupported CABLE In 16ch choice to standard CABLE Input."""

    if "cable in 16ch" not in saved.casefold():
        return saved
    replacement = next(
        (
            label
            for label in available
            if "cable input" in label.casefold()
            and "16ch" not in label.casefold()
        ),
        "",
    )
    return replacement or saved


def _driver_tag(name: str) -> str | None:
    matches = re.findall(r"\(([^()]+)\)", name)
    if not matches:
        return None
    tag = matches[-1].strip().casefold()
    return tag or None


def find_matching_input(
    output: AudioDevice, devices: Iterable[AudioDevice]
) -> AudioDevice | None:
    """Find the capture endpoint belonging to the same driver as an output."""

    tag = _driver_tag(output.name)
    if tag is None:
        return None
    candidates = [
        device
        for device in devices
        if device.max_input_channels > 0
        and not device.is_loopback
        and "wasapi" in device.host_api.casefold()
        and tag in device.name.casefold()
    ]
    if not candidates:
        return None
    candidates.sort(key=lambda device: (not is_virtual_device(device.name), device.index))
    return candidates[0]
