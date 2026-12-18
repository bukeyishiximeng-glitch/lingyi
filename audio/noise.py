"""Small dependency-free microphone cleanup for the real-time prototype."""

from __future__ import annotations

import numpy as np


def reduce_microphone_noise(samples: np.ndarray, sample_rate: int = 16000) -> np.ndarray:
    """Apply a conservative high-pass filter and noise gate to float PCM samples.

    This is intentionally light: it removes DC/low-frequency rumble and quiet
    background noise without trying to replace a dedicated denoiser.
    """
    if samples.size == 0:
        return samples
    data = np.asarray(samples, dtype=np.float32)

    # First-order high-pass around 90 Hz, useful for wind and desk rumble.
    rc = 1.0 / (2.0 * np.pi * 90.0)
    alpha = rc / (rc + 1.0 / sample_rate)
    filtered = np.empty_like(data)
    previous_input = 0.0
    previous_output = 0.0
    for index, value in enumerate(data):
        current = alpha * (previous_output + float(value) - previous_input)
        filtered[index] = current
        previous_input = float(value)
        previous_output = current

    # Gate only very quiet samples; speech and normal consonants remain intact.
    threshold = 0.008
    magnitude = np.abs(filtered)
    filtered[magnitude < threshold] *= 0.18
    return np.clip(filtered, -1.0, 1.0)
