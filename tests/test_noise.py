import numpy as np

from audio.noise import reduce_microphone_noise


def test_noise_reduction_keeps_speech_band_and_reduces_quiet_noise():
    quiet = np.full(1600, 0.003, dtype=np.float32)
    result = reduce_microphone_noise(quiet)
    assert float(np.max(np.abs(result))) < 0.003

    tone = (0.1 * np.sin(np.arange(1600, dtype=np.float32) * 2 * np.pi * 440 / 16000)).astype(np.float32)
    result = reduce_microphone_noise(tone)
    assert float(np.max(np.abs(result))) > 0.05
