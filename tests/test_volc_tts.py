import base64
import json
import tempfile
import unittest
from unittest import mock
import uuid
import wave
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import requests

from app.settings_store import AppSettingsStore, DEFAULT_APP_SETTINGS
from pipeline.voices import KOKORO_FILE_SIZES, LocalVoiceSynthesizer
from pipeline.volc_tts import (
    DEFAULT_VOLC_TTS_RESOURCE_ID,
    DEFAULT_VOLC_TTS_SPEAKER,
    VOLC_TTS_PRESET_SPEAKERS,
    VOLC_TTS_SAMPLE_RATE,
    VOLC_TTS_URL,
    VolcengineTtsError,
    VolcengineTtsSynthesizer,
)


class FakeStreamResponse:
    def __init__(self, lines, *, status_error=None):
        self._lines = list(lines)
        self._status_error = status_error
        self.closed = False
        self.iter_decode_unicode_args = []

    def raise_for_status(self):
        if self._status_error is not None:
            raise self._status_error

    def iter_lines(self, decode_unicode=False):
        self.iter_decode_unicode_args.append(decode_unicode)
        for line in self._lines:
            if decode_unicode and isinstance(line, bytes):
                yield line.decode("utf-8")
            else:
                yield line

    def close(self):
        self.closed = True


class FakeSession:
    def __init__(self, response, *, post_error=None):
        self.response = response
        self.post_error = post_error
        self.calls = []
        self.closed = False

    def post(self, url, *, headers=None, json=None, timeout=None, stream=None):
        self.calls.append(
            {
                "url": url,
                "headers": dict(headers or {}),
                "json": json,
                "timeout": timeout,
                "stream": stream,
            }
        )
        if self.post_error is not None:
            raise self.post_error
        return self.response

    def close(self):
        self.closed = True


class FakeSapi:
    def __init__(self):
        self.calls = []
        self.closed = False

    def synthesize(self, text, language, output_path, voice=None):
        self.calls.append((text, language, voice))
        Path(output_path).write_bytes(b"RIFF-fallback")
        return Path(output_path)

    def close(self):
        self.closed = True


class FakeKokoroTts:
    def __init__(self):
        self.calls = []

    def generate(self, text, sid, speed=1.0):
        self.calls.append((text, sid, speed))
        return SimpleNamespace(
            samples=np.full(120, 0.1, dtype=np.float32),
            sample_rate=24000,
        )


def _install_dummy_kokoro(directory: Path) -> None:
    directory.mkdir(parents=True, exist_ok=True)
    for filename in KOKORO_FILE_SIZES:
        (directory / filename).write_bytes(b"x")


class VolcengineTtsTests(unittest.TestCase):
    def test_requires_non_empty_api_key(self):
        with self.assertRaises(ValueError):
            VolcengineTtsSynthesizer("")
        with self.assertRaises(ValueError):
            VolcengineTtsSynthesizer("   ")

    def test_requires_non_empty_text(self):
        session = FakeSession(FakeStreamResponse([]))
        synth = VolcengineTtsSynthesizer("dummy-key", session=session)
        with tempfile.TemporaryDirectory() as directory:
            with self.assertRaises(ValueError):
                synth.synthesize("   ", "zh", Path(directory) / "out.wav")
        self.assertEqual(session.calls, [])

    def test_streaming_ndjson_request_format_and_wav_output(self):
        pcm_part_1 = b"\x01\x00\x02\x00" * 10
        pcm_part_2 = b"\x03\x00\x04\x00" * 15
        expected_pcm = pcm_part_1 + pcm_part_2
        lines = [
            "",
            json.dumps(
                {"code": 0, "data": base64.b64encode(pcm_part_1).decode("ascii")}
            ),
            json.dumps(
                {"code": 0, "data": base64.b64encode(pcm_part_2).decode("ascii")}
            ),
            json.dumps({"code": 20000000, "message": "ok"}),
            json.dumps(
                {"code": 0, "data": base64.b64encode(b"\xff\xff").decode("ascii")}
            ),
        ]
        response = FakeStreamResponse(lines)
        session = FakeSession(response)
        synth = VolcengineTtsSynthesizer(
            "dummy-api-key",
            resource_id="seed-tts-2.0",
            speaker=DEFAULT_VOLC_TTS_SPEAKER,
            sample_rate=VOLC_TTS_SAMPLE_RATE,
            timeout=6.5,
            session=session,
        )

        with tempfile.TemporaryDirectory() as directory:
            output_path = Path(directory) / "nested" / "volc.wav"
            result = synth.synthesize("  你好世界  ", "zh", output_path)
            self.assertEqual(result, output_path)
            self.assertTrue(response.closed)

            self.assertEqual(len(session.calls), 1)
            call = session.calls[0]
            self.assertEqual(call["url"], VOLC_TTS_URL)
            self.assertTrue(call["stream"])
            self.assertEqual(call["timeout"], 6.5)

            headers = call["headers"]
            self.assertEqual(headers["X-Api-Key"], "dummy-api-key")
            self.assertEqual(headers["X-Api-Resource-Id"], DEFAULT_VOLC_TTS_RESOURCE_ID)
            self.assertEqual(headers["Content-Type"], "application/json")
            parsed_uuid = uuid.UUID(headers["X-Api-Request-Id"])
            self.assertEqual(parsed_uuid.version, 4)

            self.assertEqual(
                call["json"],
                {
                    "user": {"uid": "lingyi"},
                    "req_params": {
                        "text": "你好世界",
                        "speaker": DEFAULT_VOLC_TTS_SPEAKER,
                        "audio_params": {
                            "format": "pcm",
                            "sample_rate": VOLC_TTS_SAMPLE_RATE,
                        },
                    },
                },
            )

            with wave.open(str(output_path), "rb") as wav_file:
                self.assertEqual(wav_file.getnchannels(), 1)
                self.assertEqual(wav_file.getsampwidth(), 2)
                self.assertEqual(wav_file.getframerate(), VOLC_TTS_SAMPLE_RATE)
                frames = wav_file.readframes(wav_file.getnframes())
                self.assertEqual(frames, expected_pcm)
                self.assertEqual(len(frames), len(expected_pcm))

        # External session should not be closed by VolcengineTtsSynthesizer.close()
        synth.close()
        self.assertFalse(session.closed)

    def test_volc_voice_prefix_overrides_default_speaker(self):
        pcm = b"\x10\x00\x20\x00" * 4
        response = FakeStreamResponse(
            [
                json.dumps(
                    {
                        "code": 20000000,
                        "data": base64.b64encode(pcm).decode("ascii"),
                    }
                )
            ]
        )
        session = FakeSession(response)
        synth = VolcengineTtsSynthesizer("dummy-key", session=session)
        with tempfile.TemporaryDirectory() as directory:
            output = Path(directory) / "override.wav"
            synth.synthesize(
                "Hello team",
                "en",
                output,
                voice="volc:zh_male_custom_bigtts",
            )
        self.assertEqual(
            session.calls[0]["json"]["req_params"]["speaker"],
            "zh_male_custom_bigtts",
        )

    def test_api_error_code_raises_volc_tts_error(self):
        response = FakeStreamResponse(
            [json.dumps({"code": 40100001, "message": "unauthorized"})]
        )
        session = FakeSession(response)
        synth = VolcengineTtsSynthesizer("dummy-key", session=session)
        with tempfile.TemporaryDirectory() as directory:
            with self.assertRaises(VolcengineTtsError):
                synth.synthesize("测试", "zh", Path(directory) / "err.wav")
        self.assertTrue(response.closed)

    def test_empty_audio_raises_volc_tts_error(self):
        response = FakeStreamResponse([json.dumps({"code": 20000000, "data": ""})])
        session = FakeSession(response)
        synth = VolcengineTtsSynthesizer("dummy-key", session=session)
        with tempfile.TemporaryDirectory() as directory:
            with self.assertRaisesRegex(VolcengineTtsError, "空音频"):
                synth.synthesize("测试", "zh", Path(directory) / "empty.wav")

    def test_odd_byte_pcm_raises_volc_tts_error(self):
        for bad_pcm in (b"\x01", b"\x01\x02\x03"):
            response = FakeStreamResponse(
                [
                    json.dumps(
                        {
                            "code": 20000000,
                            "data": base64.b64encode(bad_pcm).decode("ascii"),
                        }
                    )
                ]
            )
            session = FakeSession(response)
            synth = VolcengineTtsSynthesizer("dummy-key", session=session)
            with tempfile.TemporaryDirectory() as directory:
                output = Path(directory) / "odd.wav"
                with self.assertRaisesRegex(VolcengineTtsError, "无效 PCM 音频"):
                    synth.synthesize("测试", "zh", output)
                self.assertFalse(output.exists())

    def test_premature_eof_without_completion_code_raises_error(self):
        pcm = b"\x01\x00\x02\x00" * 4
        response = FakeStreamResponse(
            [json.dumps({"code": 0, "data": base64.b64encode(pcm).decode("ascii")})]
        )
        session = FakeSession(response)
        synth = VolcengineTtsSynthesizer("dummy-key", session=session)
        with tempfile.TemporaryDirectory() as directory:
            output = Path(directory) / "truncated.wav"
            with self.assertRaisesRegex(VolcengineTtsError, "未正常结束"):
                synth.synthesize("测试", "zh", output)
            self.assertFalse(output.exists())

    def test_http_and_os_errors_are_wrapped_as_volc_tts_error(self):
        http_response = FakeStreamResponse(
            [], status_error=requests.HTTPError("503 Service Unavailable")
        )
        synth_http = VolcengineTtsSynthesizer(
            "dummy-key", session=FakeSession(http_response)
        )
        with tempfile.TemporaryDirectory() as directory:
            with self.assertRaisesRegex(VolcengineTtsError, "503"):
                synth_http.synthesize("测试", "zh", Path(directory) / "http.wav")
        self.assertTrue(http_response.closed)

        synth_os = VolcengineTtsSynthesizer(
            "dummy-key",
            session=FakeSession(None, post_error=OSError("connection reset")),
        )
        with tempfile.TemporaryDirectory() as directory:
            with self.assertRaisesRegex(VolcengineTtsError, "connection reset"):
                synth_os.synthesize("测试", "zh", Path(directory) / "os.wav")

    def test_bytes_utf8_lines_decode_properly_with_decode_unicode_false(self):
        pcm = b"\x05\x00\x06\x00" * 6
        raw_lines = [
            json.dumps(
                {
                    "code": 0,
                    "message": "合成中",
                    "data": base64.b64encode(pcm).decode("ascii"),
                },
                ensure_ascii=False,
            ).encode("utf-8"),
            json.dumps({"code": 20000000, "message": "完成"}, ensure_ascii=False).encode(
                "utf-8"
            ),
        ]
        response = FakeStreamResponse(raw_lines)
        synth = VolcengineTtsSynthesizer("dummy-key", session=FakeSession(response))
        with tempfile.TemporaryDirectory() as directory:
            output = Path(directory) / "utf8.wav"
            synth.synthesize("你好", "zh", output)
            self.assertEqual(response.iter_decode_unicode_args, [False])
            with wave.open(str(output), "rb") as wav_file:
                self.assertEqual(wav_file.readframes(wav_file.getnframes()), pcm)

        err_response = FakeStreamResponse(
            [
                json.dumps(
                    {"code": 40100001, "message": "鉴权失败"}, ensure_ascii=False
                ).encode("utf-8")
            ]
        )
        synth_err = VolcengineTtsSynthesizer(
            "dummy-key", session=FakeSession(err_response)
        )
        with tempfile.TemporaryDirectory() as directory:
            with self.assertRaisesRegex(VolcengineTtsError, "鉴权失败"):
                synth_err.synthesize("你好", "zh", Path(directory) / "err.wav")

    def test_atomic_write_preserves_existing_file_and_cleans_temp_on_failure(self):
        pcm = b"\x01\x00\x02\x00" * 8
        response = FakeStreamResponse(
            [
                json.dumps(
                    {
                        "code": 20000000,
                        "data": base64.b64encode(pcm).decode("ascii"),
                    }
                )
            ]
        )
        synth = VolcengineTtsSynthesizer("dummy-key", session=FakeSession(response))
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            output = root / "existing.wav"
            output.write_bytes(b"OLD-VALID-WAV")
            with mock.patch("pipeline.volc_tts.os.replace", side_effect=OSError("disk full")):
                with self.assertRaises(OSError):
                    synth.synthesize("测试", "zh", output)
            self.assertEqual(output.read_bytes(), b"OLD-VALID-WAV")
            self.assertEqual(list(root.glob("*.wav.tmp")), [])

    def test_preset_speakers_defined(self):
        self.assertTrue(len(VOLC_TTS_PRESET_SPEAKERS) >= 1)
        self.assertEqual(VOLC_TTS_PRESET_SPEAKERS[0][0], DEFAULT_VOLC_TTS_SPEAKER)

    def test_settings_store_volc_tts_defaults(self):
        self.assertIs(DEFAULT_APP_SETTINGS["volc_tts_enabled"], False)
        self.assertEqual(
            DEFAULT_APP_SETTINGS["volc_tts_resource_id"],
            DEFAULT_VOLC_TTS_RESOURCE_ID,
        )
        self.assertEqual(DEFAULT_APP_SETTINGS["volc_tts_speaker"], "")
        with tempfile.TemporaryDirectory() as directory:
            loaded = AppSettingsStore(Path(directory) / "settings.json").load()
            self.assertIs(loaded["volc_tts_enabled"], False)
            self.assertEqual(loaded["volc_tts_resource_id"], "seed-tts-2.0")
            self.assertEqual(loaded["volc_tts_speaker"], "")

    def test_local_synthesizer_uses_volc_and_falls_back_on_error(self):
        class FailingVolcTts:
            def __init__(self):
                self.calls = []
                self.closed = False

            def synthesize(self, text, language, output_path, voice=None):
                self.calls.append((text, language, voice))
                raise VolcengineTtsError("network down")

            def close(self):
                self.closed = True

        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            voice_dir = root / "kokoro"
            _install_dummy_kokoro(voice_dir)
            sapi = FakeSapi()
            kokoro = FakeKokoroTts()
            volc = FailingVolcTts()
            synth = LocalVoiceSynthesizer(
                voice_dir,
                sapi=sapi,
                tts_loader=lambda _path: kokoro,
                volc_tts=volc,
            )
            output = root / "fallback.wav"
            with self.assertLogs("pipeline.voices", level="WARNING") as captured:
                result = synth.synthesize(
                    "敌人来了", "zh", output, voice="volc:zh_male_custom"
                )
            self.assertTrue(
                any("火山引擎 TTS 失败，已回退本地音色" in msg for msg in captured.output)
            )
            self.assertEqual(result, output)
            self.assertTrue(output.is_file())
            self.assertEqual(
                volc.calls, [("敌人来了", "zh", "volc:zh_male_custom")]
            )
            self.assertEqual(len(kokoro.calls), 1)
            self.assertEqual(sapi.calls, [])

            # Explicit sapi: voice should bypass volc_tts completely
            sapi_output = root / "sapi.wav"
            synth.synthesize(
                "系统播报", "zh", sapi_output, voice="sapi:Microsoft Huihui Desktop"
            )
            self.assertEqual(len(volc.calls), 1)
            self.assertEqual(
                sapi.calls,
                [("系统播报", "zh", "sapi:Microsoft Huihui Desktop")],
            )

            synth.close()
            self.assertTrue(volc.closed)
            self.assertTrue(sapi.closed)

    def test_local_synthesizer_prefers_volc_when_succeeding(self):
        class OkVolcTts:
            def __init__(self):
                self.calls = []
                self.closed = False

            def synthesize(self, text, language, output_path, voice=None):
                self.calls.append((text, language, voice))
                Path(output_path).write_bytes(b"RIFF-volc")
                return Path(output_path)

            def close(self):
                self.closed = True

        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            sapi = FakeSapi()
            volc = OkVolcTts()
            synth = LocalVoiceSynthesizer(
                root / "missing_kokoro",
                sapi=sapi,
                volc_tts=volc,
            )
            output = root / "volc_ok.wav"
            result = synth.synthesize("你好", "zh", output, voice="kokoro:zf_001")
            self.assertEqual(result, output)
            self.assertEqual(output.read_bytes(), b"RIFF-volc")
            self.assertEqual(volc.calls, [("你好", "zh", "kokoro:zf_001")])
            self.assertEqual(sapi.calls, [])
            synth.close()
            self.assertTrue(volc.closed)
            self.assertTrue(sapi.closed)

    def test_local_synthesizer_falls_back_to_sapi_when_no_local_pack(self):
        class FailingVolcTts:
            def synthesize(self, text, language, output_path, voice=None):
                raise RuntimeError("timeout")

            def close(self):
                pass

        with tempfile.TemporaryDirectory() as directory:
            sapi = FakeSapi()
            synth = LocalVoiceSynthesizer(
                Path(directory) / "missing_kokoro",
                sapi=sapi,
                volc_tts=FailingVolcTts(),
            )
            output = Path(directory) / "sapi_fallback.wav"
            with self.assertLogs("pipeline.voices", level="WARNING"):
                result = synth.synthesize("你好", "zh", output)
            self.assertEqual(result, output)
            self.assertEqual(sapi.calls, [("你好", "zh", None)])


if __name__ == "__main__":
    unittest.main()
