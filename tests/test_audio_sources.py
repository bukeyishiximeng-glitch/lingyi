import unittest

from audio.sources import APPLICATION_KIND, AudioSource, build_capture_target, format_source


class AudioSourceTests(unittest.TestCase):
    def test_format_system_source(self) -> None:
        source = AudioSource("system", "全部声音", None, None, True)
        row = format_source(source)
        self.assertIn("系统", row)
        self.assertIn("全部声音", row)

    def test_format_application_source(self) -> None:
        source = AudioSource(APPLICATION_KIND, "游戏.exe", 1234, r"C:\Games\ExampleGame\game.exe", True)
        row = format_source(source)
        self.assertIn("软件", row)
        self.assertIn("pid=  1234", row)

    def test_application_target_requires_pid_or_name(self) -> None:
        with self.assertRaisesRegex(ValueError, "--pid"):
            build_capture_target(APPLICATION_KIND, None, None)


if __name__ == "__main__":
    unittest.main()
