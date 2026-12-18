import tempfile
import unittest
from pathlib import Path

from app.hotkeys import detect_pressed_key, is_key_down, key_display_name
from app.settings_store import AppSettingsStore


class FakeUser32:
    def __init__(self, down=()):
        self.down = set(down)

    def GetAsyncKeyState(self, vk: int) -> int:
        return -32768 if vk in self.down else 0


class AppSettingsTests(unittest.TestCase):
    def test_round_trip_and_defaults(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "app_settings.json"
            store = AppSettingsStore(path)
            defaults = store.load()
            self.assertEqual(defaults["ptt_key_vk"], 0xA5)
            defaults["volc_api_key"] = "test-key"
            store.save(defaults)
            self.assertEqual(AppSettingsStore(path).load()["volc_api_key"], "test-key")

    def test_hotkey_detection_prefers_normal_keys(self):
        user32 = FakeUser32({0xA0, 0x41})
        self.assertEqual(detect_pressed_key(user32), 0x41)
        self.assertEqual(key_display_name(0x41), "A")
        self.assertTrue(is_key_down(user32, 0x41))
        self.assertFalse(is_key_down(user32, 0x42))


if __name__ == "__main__":
    unittest.main()
