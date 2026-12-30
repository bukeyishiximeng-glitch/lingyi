"""Small dependency-free microphone cleanup for the real-time prototype."""

from __future__ import annotations

import numpy as np

_HIGHPASS_BLOCK_SIZE = 256


class MicrophoneNoiseReducer:
    """Stateful vectorized first-order high-pass filter and soft noise gate."""

    def __init__(
        self,
        sample_rate: int = 16000,
        cutoff_hz: float = 90.0,
        gate_threshold: float = 0.008,
        gate_attenuation: float = 0.18,
    ) -> None:
        if sample_rate <= 0:
            raise ValueError("sample_rate must be positive")
        if cutoff_hz <= 0 or cutoff_hz >= 0.5 * sample_rate:
            raise ValueError("cutoff_hz must be between 0 and Nyquist frequency")
        self.sample_rate = sample_rate
        self.cutoff_hz = cutoff_hz
        self.gate_threshold = gate_threshold
        self.gate_attenuation = gate_attenuation

        rc = 1.0 / (2.0 * np.pi * float(cutoff_hz))
        self._alpha = float(rc / (rc + 1.0 / float(sample_rate)))
        self._powers = self._alpha ** np.arange(
            1, _HIGHPASS_BLOCK_SIZE + 1, dtype=np.float64
        )
        self._inv_powers = 1.0 / self._powers
        self.prev_input: float = 0.0
        self.prev_output: float = 0.0

    def reset(self) -> None:
        self.prev_input = 0.0
        self.prev_output = 0.0

    def process(self, samples: np.ndarray) -> np.ndarray:
        if samples.size == 0:
            return (
                samples
                if isinstance(samples, np.ndarray) and samples.dtype == np.float32
                else np.asarray(samples, dtype=np.float32)
            )
        data = np.asarray(samples, dtype=np.float32)
        flat = data.reshape(-1).astype(np.float64)
        total = flat.size
        out = np.empty(total, dtype=np.float64)

        alpha = self._alpha
        prev_in = self.prev_input
        prev_out = self.prev_output

        for start in range(0, total, _HIGHPASS_BLOCK_SIZE):
            end = min(start + _HIGHPASS_BLOCK_SIZE, total)
            block = flat[start:end]
            block_len = end - start

            w = np.empty(block_len, dtype=np.float64)
            w[0] = block[0] - prev_in
            if block_len > 1:
                np.subtract(block[1:], block[:-1], out=w[1:])
            w *= alpha

            powers = self._powers[:block_len]
            inv_powers = self._inv_powers[:block_len]
            y_block = powers * (prev_out + np.cumsum(w * inv_powers))
            out[start:end] = y_block

            prev_in = float(block[-1])
            prev_out = float(y_block[-1])

        self.prev_input = prev_in
        self.prev_output = prev_out

        filtered = out.astype(np.float32)
        if self.gate_threshold > 0.0:
            filtered[np.abs(filtered) < self.gate_threshold] *= np.float32(
                self.gate_attenuation
            )
        np.clip(filtered, -1.0, 1.0, out=filtered)
        return filtered.reshape(data.shape)


def reduce_microphone_noise(samples: np.ndarray, sample_rate: int = 16000) -> np.ndarray:
    """Apply a conservative high-pass filter and noise gate to float PCM samples.

    This is intentionally light: it removes DC/low-frequency rumble and quiet
    background noise without trying to replace a dedicated denoiser.
    """
    if samples.size == 0:
        return samples
    return MicrophoneNoiseReducer(sample_rate=sample_rate).process(samples)
