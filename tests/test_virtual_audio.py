import unittest

from audio.devices import AudioDevice
from virtual_audio.routing import (
    find_matching_input,
    is_virtual_device,
    normalize_virtual_output_label,
    virtual_audio_availability,
    virtual_device_priority,
)


class VirtualAudioRoutingTests(unittest.TestCase):
    def test_driver_setup_is_optional_when_a_virtual_pair_already_exists(self):
        cable_in = "CABLE Input (VB-Audio Virtual Cable) (设备 12)"
        cable_out = "CABLE Output (VB-Audio Virtual Cable) (设备 18)"
        other_in = "Voicemeeter Input (VB-Audio Voicemeeter VAIO) (设备 15)"
        other_out = "Voicemeeter Output (VB-Audio Voicemeeter VAIO) (设备 19)"
        self.assertEqual(virtual_audio_availability({}, []), (False, False))
        self.assertEqual(virtual_audio_availability({}, [cable_out]), (False, True))
        self.assertEqual(
            virtual_audio_availability({cable_in: cable_out}, [cable_out]),
            (True, True),
        )
        self.assertEqual(
            virtual_audio_availability({other_in: other_out}, [other_out]),
            (True, False),
        )

    def test_detects_and_matches_virtual_audio_pair(self):
        output = AudioDevice(
            23, "扬声器 (Test Virtual Audio Driver)", "Windows WASAPI", 0, 2, 48000, False
        )
        input_device = AudioDevice(
            29,
            "麦克风阵列 (Test Virtual Audio Driver)",
            "Windows WASAPI",
            2,
            0,
            48000,
            False,
        )
        physical = AudioDevice(
            30, "Headset Microphone (INZONE H5 - Chat)", "Windows WASAPI", 1, 0, 48000, False
        )
        self.assertTrue(is_virtual_device(output.name))
        self.assertFalse(is_virtual_device(physical.name))
        self.assertEqual(find_matching_input(output, [physical, input_device]), input_device)

    def test_halo_driver_is_not_auto_selected(self):
        halo = AudioDevice(
            23,
            "扬声器 (Halo Virtual Audio Driver)",
            "Windows WASAPI",
            0,
            2,
            48000,
            False,
        )
        cable = AudioDevice(
            24,
            "CABLE Input (VB-Audio Virtual Cable)",
            "Windows WASAPI",
            0,
            2,
            48000,
            False,
        )
        self.assertFalse(is_virtual_device(halo.name))
        self.assertTrue(is_virtual_device(cable.name))
        cable_16ch = AudioDevice(
            29,
            "CABLE In 16ch (VB-Audio Virtual Cable)",
            "Windows WASAPI",
            0,
            6,
            44100,
            False,
        )
        self.assertLess(
            virtual_device_priority(cable.name),
            virtual_device_priority(cable_16ch.name),
        )
        available = [
            cable.name,
            cable_16ch.name,
            "CABLE Output (VB-Audio Virtual Cable) (设备 38)",
        ]
        self.assertEqual(
            normalize_virtual_output_label(cable_16ch.name, available),
            cable.name,
        )

    def test_unrelated_output_has_no_virtual_input(self):
        output = AudioDevice(
            26, "Headphones (INZONE H5 - Game)", "Windows WASAPI", 0, 2, 48000, False
        )
        physical = AudioDevice(
            30, "Headset Microphone (INZONE H5 - Chat)", "Windows WASAPI", 1, 0, 48000, False
        )
        self.assertIsNone(find_matching_input(output, [physical]))


if __name__ == "__main__":
    unittest.main()
