import tempfile
import unittest
import wave
import zipfile
from pathlib import Path
from types import SimpleNamespace

import numpy as np

from pipeline.voices import (
    AUTO_VOICE,
    AUTO_VOICE_LABEL,
    KOKORO_FILE_SIZES,
    MELO_REQUIRED_FILES,
    MELO_VOICE,
    MELO_VOICE_LABEL,
    SAPI_VOICE,
    LocalVoiceSynthesizer,
    available_voice_choices,
    available_unified_voice_choices,
    default_voice,
    import_voice_pack,
    is_backend_installed,
    is_melo_installed,
)


def _install_dummy_kokoro(directory: Path) -> None:
    directory.mkdir(parents=True, exist_ok=True)
    for filename in KOKORO_FILE_SIZES:
        (directory / filename).write_bytes(b"x")


def _install_dummy_melo(directory: Path) -> None:
    directory.mkdir(parents=True, exist_ok=True)
    for filename in MELO_REQUIRED_FILES:
        (directory / filename).write_bytes(b"x")


class FakeSapi:
    def __init__(self):
        self.calls = []
        self.closed = False

    def synthesize(self, text, language, output_path, voice=None):
        self.calls.append((text, language, voice))
        Path(output_path).write_bytes(b"RIFF")
        return Path(output_path)

    def close(self):
        self.closed = True


class FakeKokoroTts:
    def __init__(self):
        self.calls = []

    def generate(self, text, sid, speed=1.0):
        self.calls.append((text, sid, speed))
        return SimpleNamespace(
            samples=np.full(240, 0.1, dtype=np.float32),
            sample_rate=24000,
        )


class VoiceCatalogTests(unittest.TestCase):
    def test_catalog_requires_model_and_lists_curated_kokoro_voices(self):
        with tempfile.TemporaryDirectory() as directory:
            voice_dir = Path(directory)
            self.assertFalse(is_backend_installed(voice_dir))
            choices = available_voice_choices(voice_dir, "zh")
            self.assertIn((SAPI_VOICE, "系统语音（旧版）"), choices)
            self.assertFalse(any(voice_id.startswith("kokoro:") for voice_id, _ in choices))
            self.assertEqual(default_voice("zh", voice_dir), SAPI_VOICE)

            _install_dummy_kokoro(voice_dir)
            self.assertTrue(is_backend_installed(voice_dir))
            zh_choices = available_voice_choices(voice_dir, "zh")
            self.assertEqual(zh_choices[0][0], "kokoro:zf_001")
            self.assertIn(("kokoro:zm_080", "中文 · 男声 3"), zh_choices)
            self.assertNotIn("kokoro:af_maple", [voice_id for voice_id, _ in zh_choices])
            en_choices = available_voice_choices(voice_dir, "en")
            self.assertEqual(en_choices[0][0], "kokoro:af_sol")
            self.assertEqual(default_voice("zh", voice_dir), "kokoro:zf_001")
            self.assertEqual(default_voice("en", voice_dir), "kokoro:af_sol")

    def test_missing_backend_falls_back_to_sapi(self):
        with tempfile.TemporaryDirectory() as directory:
            sapi = FakeSapi()
            synth = LocalVoiceSynthesizer(Path(directory), sapi=sapi)
            output = Path(directory) / "out.wav"
            result = synth.synthesize(
                "你好", "zh", output, voice="kokoro:zf_001"
            )
            self.assertEqual(result, output)
            self.assertEqual(sapi.calls, [("你好", "zh", "kokoro:zf_001")])
            synth.close()
            self.assertTrue(sapi.closed)

    def test_installed_kokoro_voice_is_loaded_once_and_written_as_wav(self):
        with tempfile.TemporaryDirectory() as directory:
            voice_dir = Path(directory)
            _install_dummy_kokoro(voice_dir)
            sapi = FakeSapi()
            tts = FakeKokoroTts()
            loaded = []

            def load(path):
                loaded.append(path)
                return tts

            synth = LocalVoiceSynthesizer(
                voice_dir, sapi=sapi, tts_loader=load
            )
            output = voice_dir / "out.wav"
            synth.synthesize("你好", "zh", output, voice="kokoro:zf_001")
            synth.synthesize("再见", "zh", output, voice="kokoro:zm_009")
            synth.synthesize("Two enemies pushing B.", "en", output)
            self.assertEqual(len(loaded), 1)
            self.assertEqual(
                tts.calls,
                [("你好", 3, 1.0), ("再见", 58, 1.0), ("Two enemies pushing B.", 1, 1.0)],
            )
            self.assertEqual(sapi.calls, [])
            with wave.open(str(output), "rb") as wav_file:
                self.assertEqual(wav_file.getnchannels(), 1)
                self.assertEqual(wav_file.getframerate(), 24000)
                self.assertEqual(wav_file.getnframes(), 240)

    def test_extra_voice_pack_is_listed_and_uses_its_own_model_directory(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            default_dir = root / "kokoro-v1_1"
            library_dir = root / "voices"
            pack_dir = library_dir / "kokoro_v1_0"
            _install_dummy_kokoro(default_dir)
            _install_dummy_kokoro(pack_dir)

            zh_choices = available_voice_choices(
                default_dir, "zh", voice_library_dir=library_dir
            )
            en_choices = available_voice_choices(
                default_dir, "en", voice_library_dir=library_dir
            )
            self.assertIn(
                ("kokoro_v1_0:zf_xiaobei", "扩展 · 中文女声 1"), zh_choices
            )
            self.assertIn(
                ("kokoro_v1_0:af_heart", "扩展 · 英文 Heart"), en_choices
            )
            unified = available_unified_voice_choices(
                default_dir, voice_library_dir=library_dir
            )
            unified_ids = [voice_id for voice_id, _ in unified]
            self.assertEqual(unified[0], (AUTO_VOICE, AUTO_VOICE_LABEL))
            self.assertNotIn(MELO_VOICE, unified_ids)
            melo_dir = root / "melo-tts-zh_en"
            self.assertFalse(is_melo_installed(melo_dir))
            _install_dummy_melo(melo_dir)
            self.assertTrue(is_melo_installed(melo_dir))
            unified = available_unified_voice_choices(
                default_dir, voice_library_dir=library_dir
            )
            self.assertEqual(unified[1], (MELO_VOICE, MELO_VOICE_LABEL))
            self.assertIn("kokoro:zf_001", unified_ids)
            self.assertIn("kokoro:af_maple", unified_ids)
            self.assertIn("kokoro_v1_0:zf_xiaobei", unified_ids)
            self.assertIn("kokoro_v1_0:af_heart", unified_ids)
            self.assertEqual(unified[-1], (SAPI_VOICE, "系统语音（按语言自动）"))
            self.assertFalse(any(voice_id.startswith("sapi:") for voice_id in unified_ids))

            tts = FakeKokoroTts()
            loaded: list[Path] = []
            synth = LocalVoiceSynthesizer(
                default_dir,
                voice_library_dir=library_dir,
                sapi=FakeSapi(),
                tts_loader=lambda path: (loaded.append(path), tts)[1],
            )
            output = root / "extra.wav"
            synth.synthesize(
                "你好", "zh", output, voice="kokoro_v1_0:zf_xiaobei"
            )
            self.assertEqual(loaded, [pack_dir])
            self.assertEqual(tts.calls, [("你好", 33, 1.0)])

    def test_melo_voice_uses_melo_model_and_writes_44k_wav(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            default_dir = root / "kokoro-v1_1"
            melo_dir = root / "melo-tts-zh_en"
            _install_dummy_kokoro(default_dir)
            _install_dummy_melo(melo_dir)
            loaded: list[Path] = []

            class MeloTts(FakeKokoroTts):
                def generate(self, text, sid, speed=1.0):
                    self.calls.append((text, sid, speed))
                    return SimpleNamespace(
                        samples=np.full(441, 0.1, dtype=np.float32),
                        sample_rate=44100,
                    )

            tts = MeloTts()
            synth = LocalVoiceSynthesizer(
                default_dir,
                sapi=FakeSapi(),
                tts_loader=lambda path: (loaded.append(path), tts)[1],
            )
            output = root / "melo.wav"
            synth.synthesize(
                "你好 hello", "zh", output, voice=MELO_VOICE
            )
            self.assertEqual(loaded, [melo_dir])
            self.assertEqual(tts.calls, [("你好 hello", 0, 1.0)])
            with wave.open(str(output), "rb") as wav_file:
                self.assertEqual(wav_file.getframerate(), 44100)
                self.assertEqual(wav_file.getnframes(), 441)

    def test_import_rejects_zip_without_kokoro_files_and_cleans_temp_dir(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            archive_path = root / "bad.zip"
            with zipfile.ZipFile(archive_path, "w") as archive:
                archive.writestr("readme.txt", "not a voice pack")
            library_dir = root / "voices"
            with self.assertRaisesRegex(RuntimeError, "缺少"):
                import_voice_pack(archive_path, library_dir)
            self.assertEqual(list(library_dir.iterdir()), [])


if __name__ == "__main__":
    unittest.main()
