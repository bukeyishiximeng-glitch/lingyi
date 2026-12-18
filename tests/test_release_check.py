import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

from app.release_check import (
    check_audio_devices,
    check_dependencies,
    check_disk_space,
    check_models,
    check_python,
    check_virtual_audio,
    check_windows,
)
from audio.devices import AudioDevice


class ReleaseCheckTests(unittest.TestCase):
    def test_windows_and_python_checks(self):
        self.assertEqual(
            check_windows("win32", "10.0.22631", "AMD64").status, "ok"
        )
        self.assertEqual(
            check_windows("linux", "6.0.0", "x86_64").status, "error"
        )
        self.assertEqual(
            check_windows("win32", "10.0.17763", "AMD64").status, "error"
        )
        self.assertEqual(
            check_python(SimpleNamespace(major=3, minor=14, micro=0), 2**63).status,
            "ok",
        )
        self.assertEqual(
            check_python(SimpleNamespace(major=3, minor=14, micro=0), 2**31).status,
            "error",
        )

    def test_dependency_and_disk_checks(self):
        self.assertEqual(
            check_dependencies(lambda _name: True).status, "ok"
        )
        missing = check_dependencies(lambda name: name != "faster_whisper")
        self.assertEqual(missing.status, "error")
        self.assertIn("faster_whisper", missing.detail)

        with tempfile.TemporaryDirectory() as directory:
            low = check_disk_space(
                Path(directory),
                disk_usage=lambda _root: SimpleNamespace(
                    total=10, used=9, free=1
                ),
            )
            self.assertEqual(low.status, "error")

    def test_model_checks_report_missing_and_ready_files(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            results = {result.name: result for result in check_models(root)}
            self.assertEqual(results["模型 · Whisper"].status, "error")
            self.assertEqual(results["模型 · Argos"].status, "error")
            self.assertEqual(results["模型 · Kokoro 音色"].status, "warn")

            whisper = (
                root
                / "models"
                / "whisper"
                / "models--Systran--faster-whisper-small"
                / "snapshots"
                / "abc"
            )
            whisper.mkdir(parents=True)
            (whisper / "model.bin").write_bytes(b"x")
            for pair in ("translate-en_zh-1", "translate-zh_en-1"):
                model_dir = root / "models" / "argos" / "argos-packages" / pair / "model"
                model_dir.mkdir(parents=True)
                (model_dir / "model.bin").write_bytes(b"x")
            kokoro = root / "models" / "kokoro-v1_1"
            kokoro.mkdir(parents=True)
            for filename in (
                "model.onnx",
                "voices.bin",
                "tokens.txt",
                "lexicon-us-en.txt",
                "lexicon-gb-en.txt",
                "lexicon-zh.txt",
            ):
                (kokoro / filename).write_bytes(b"x")

            results = {result.name: result for result in check_models(root)}
            self.assertTrue(all(result.status == "ok" for result in results.values()))

    def test_audio_and_virtual_audio_checks(self):
        output = AudioDevice(
            1, "扬声器 (Test Virtual Audio Driver)", "Windows WASAPI", 0, 2, 48000, False
        )
        virtual_input = AudioDevice(
            2, "麦克风阵列 (Test Virtual Audio Driver)", "Windows WASAPI", 2, 0, 48000, False
        )
        physical_input = AudioDevice(
            3, "Headset Microphone", "Windows WASAPI", 1, 0, 48000, False
        )
        devices = [output, virtual_input, physical_input]
        self.assertEqual(check_audio_devices(devices).status, "ok")
        virtual = check_virtual_audio(devices)
        self.assertEqual(virtual.status, "ok")
        self.assertIn("Test Virtual Audio Driver", virtual.detail)
        self.assertEqual(check_virtual_audio([physical_input]).status, "warn")
        self.assertEqual(check_audio_devices([physical_input]).status, "error")


if __name__ == "__main__":
    unittest.main()
