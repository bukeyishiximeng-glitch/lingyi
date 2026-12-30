import unittest

import numpy as np

from audio.noise import MicrophoneNoiseReducer, reduce_microphone_noise


def _reference_scalar_reduce(
    samples: np.ndarray,
    sample_rate: int = 16000,
    cutoff_hz: float = 90.0,
    gate_threshold: float = 0.008,
    gate_attenuation: float = 0.18,
) -> np.ndarray:
    if samples.size == 0:
        return samples
    data = np.asarray(samples, dtype=np.float32)
    rc = 1.0 / (2.0 * np.pi * cutoff_hz)
    alpha = rc / (rc + 1.0 / sample_rate)
    filtered = np.empty_like(data)
    previous_input = 0.0
    previous_output = 0.0
    for index, value in enumerate(data):
        current = alpha * (previous_output + float(value) - previous_input)
        filtered[index] = current
        previous_input = float(value)
        previous_output = current
    filtered[np.abs(filtered) < gate_threshold] *= gate_attenuation
    return np.clip(filtered, -1.0, 1.0)


def test_noise_reduction_keeps_speech_band_and_reduces_quiet_noise():
    quiet = np.full(1600, 0.003, dtype=np.float32)
    result = reduce_microphone_noise(quiet)
    assert float(np.max(np.abs(result))) < 0.003

    tone = (
        0.1 * np.sin(np.arange(1600, dtype=np.float32) * 2 * np.pi * 440 / 16000)
    ).astype(np.float32)
    result = reduce_microphone_noise(tone)
    assert float(np.max(np.abs(result))) > 0.05


class MicrophoneNoiseReducerTests(unittest.TestCase):
    def test_legacy_speech_band_and_quiet_noise(self) -> None:
        test_noise_reduction_keeps_speech_band_and_reduces_quiet_noise()

    def test_vectorized_output_matches_scalar_reference_and_clips(self) -> None:
        rng = np.random.default_rng(42)
        t = np.arange(1500, dtype=np.float32) / 16000.0
        samples = (
            0.6 * np.sin(2 * np.pi * 320.0 * t)
            + 0.8 * np.sin(2 * np.pi * 30.0 * t)
            + 0.004 * rng.standard_normal(t.size).astype(np.float32)
        ).astype(np.float32)
        samples[100] = 2.5
        samples[101] = -2.5

        expected = _reference_scalar_reduce(samples)
        actual = reduce_microphone_noise(samples)

        self.assertEqual(actual.dtype, np.float32)
        self.assertLessEqual(float(np.max(actual)), 1.0)
        self.assertGreaterEqual(float(np.min(actual)), -1.0)
        np.testing.assert_allclose(actual, expected, rtol=1e-5, atol=1e-6)

    def test_empty_input_returns_immediately(self) -> None:
        empty = np.array([], dtype=np.float32)
        self.assertEqual(reduce_microphone_noise(empty).size, 0)
        reducer = MicrophoneNoiseReducer()
        out = reducer.process(empty)
        self.assertEqual(out.size, 0)
        self.assertEqual(out.dtype, np.float32)
        self.assertEqual(reducer.prev_input, 0.0)
        self.assertEqual(reducer.prev_output, 0.0)

    def test_stateful_chunked_processing_matches_single_pass_and_reset(self) -> None:
        t = np.arange(1200, dtype=np.float32) / 16000.0
        signal = (
            0.25 * np.sin(2 * np.pi * 220.0 * t)
            + 0.15 * np.cos(2 * np.pi * 60.0 * t)
        ).astype(np.float32)

        single_pass = reduce_microphone_noise(signal)

        reducer = MicrophoneNoiseReducer()
        splits = [0, 17, 148, 480, 777, 1200]
        chunks = [reducer.process(signal[splits[i] : splits[i + 1]]) for i in range(len(splits) - 1)]
        chunked = np.concatenate(chunks)
        np.testing.assert_allclose(chunked, single_pass, rtol=1e-5, atol=1e-6)
        self.assertNotEqual(reducer.prev_output, 0.0)

        reducer.reset()
        self.assertEqual(reducer.prev_input, 0.0)
        self.assertEqual(reducer.prev_output, 0.0)
        restarted = reducer.process(signal)
        np.testing.assert_allclose(restarted, single_pass, rtol=1e-6, atol=1e-7)


if __name__ == "__main__":
    unittest.main()
