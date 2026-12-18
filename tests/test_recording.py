import unittest

from audio.recording import choose_recording_format


class RecordingFormatTests(unittest.TestCase):
    def test_stereo_device_is_capped_at_two_channels(self) -> None:
        result = choose_recording_format({"maxInputChannels": 8, "defaultSampleRate": 48000})
        self.assertEqual((result.channels, result.sample_rate, result.sample_width), (2, 48000, 2))

    def test_device_without_input_is_rejected(self) -> None:
        with self.assertRaisesRegex(ValueError, "输入声道"):
            choose_recording_format({"maxInputChannels": 0, "defaultSampleRate": 48000})


if __name__ == "__main__":
    unittest.main()
