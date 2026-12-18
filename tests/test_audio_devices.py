import unittest

from audio.devices import format_device, to_audio_device


class AudioDeviceTests(unittest.TestCase):
    def test_loopback_metadata_is_preserved(self) -> None:
        device = to_audio_device(
            {
                "index": 7,
                "name": "Headphones (loopback)",
                "maxInputChannels": 2,
                "maxOutputChannels": 0,
                "defaultSampleRate": 48000,
                "isLoopbackDevice": True,
            },
            "Windows WASAPI",
        )

        self.assertTrue(device.is_loopback)
        self.assertEqual(device.index, 7)
        self.assertIn("Headphones", format_device(device))

    def test_missing_loopback_flag_uses_name(self) -> None:
        device = to_audio_device(
            {
                "index": 2,
                "name": "Speakers (loopback)",
                "maxInputChannels": 2,
                "defaultSampleRate": 44100,
            }
        )
        self.assertTrue(device.is_loopback)


if __name__ == "__main__":
    unittest.main()
