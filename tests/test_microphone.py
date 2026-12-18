import unittest

import numpy as np

from audio.microphone import open_microphone_stream, resample_to_mono, signal_level


class _FakePyAudio:
    paInt16 = 8


class _FakeStream:
    def __init__(self, params):
        self.params = params


class _FakeAudio:
    def __init__(self, fail_channels=()):
        self.fail_channels = set(fail_channels)
        self.calls = []

    def get_device_info_by_index(self, index):
        return {
            "index": index,
            "name": "Test Microphone",
            "defaultSampleRate": 48000,
            "maxInputChannels": 2,
        }

    def open(self, **kwargs):
        self.calls.append(kwargs)
        if kwargs["channels"] in self.fail_channels:
            raise OSError("unsupported channels")
        return _FakeStream(kwargs)

    def get_default_input_device_info(self):
        return self.get_device_info_by_index(3)


class MicrophoneHelperTests(unittest.TestCase):
    def test_opens_at_native_sample_rate_and_falls_back_channels(self):
        audio = _FakeAudio(fail_channels={1})
        stream, fmt = open_microphone_stream(_FakePyAudio, audio, 7)
        self.assertIsInstance(stream, _FakeStream)
        self.assertEqual(fmt.sample_rate, 48000)
        self.assertEqual(fmt.channels, 2)
        self.assertEqual(fmt.frames_per_buffer, 1440)
        self.assertEqual(audio.calls[0]["rate"], 48000)

    def test_resamples_stereo_48k_to_mono_16k(self):
        left = np.full(4800, 1000, dtype="<i2")
        right = np.full(4800, 3000, dtype="<i2")
        interleaved = np.empty(9600, dtype="<i2")
        interleaved[0::2] = left
        interleaved[1::2] = right
        mono = resample_to_mono(interleaved.tobytes(), 2, 48000, 16000)
        self.assertEqual(mono.size, 1600)
        self.assertAlmostEqual(float(mono.mean()), 2000 / 32768, places=4)
        self.assertGreater(signal_level(mono), 0.05)


if __name__ == "__main__":
    unittest.main()
