import base64
import io
import tempfile
import threading
import time
import unittest
import wave
from pathlib import Path

import numpy as np

from audio.playback import AudioOutputPlayer
from pipeline.tts import SpeechService, WindowsSapiSynthesizer


def _write_wav(path: Path, frames: int = 220) -> None:
    with wave.open(str(path), "wb") as wav_file:
        wav_file.setnchannels(1)
        wav_file.setsampwidth(2)
        wav_file.setframerate(22050)
        wav_file.writeframes(b"\x00\x00" * frames)


def _wait_until(predicate, timeout: float = 2.0) -> bool:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return True
        time.sleep(0.01)
    return predicate()


class FakeSynth:
    def __init__(self, fail=(), block_on=None):
        self.fail = set(fail)
        self.block_on = block_on
        self.calls = []
        self.outputs = {}
        self.started = threading.Event()
        self.release = threading.Event()
        self.closed = False

    def synthesize(self, text, language, output_path, voice=None):
        self.calls.append((text, language, voice))
        if text == self.block_on:
            self.started.set()
            self.release.wait(timeout=3)
        if text in self.fail:
            raise RuntimeError("合成失败")
        _write_wav(output_path)
        self.outputs[output_path.name] = text
        return output_path

    def close(self):
        self.closed = True
        self.release.set()


class FakePlayer:
    def __init__(self):
        self.played = []
        self.closed = 0

    def play_wav(self, input_path, device_index=None, stop_event=None):
        self.played.append(Path(input_path).name)

    def close(self):
        self.closed += 1


class SpeechServiceTests(unittest.TestCase):
    def test_jobs_play_in_order_with_language(self):
        with tempfile.TemporaryDirectory() as directory:
            synth = FakeSynth()
            player = FakePlayer()
            service = SpeechService(
                synthesizer=synth,
                player=player,
                temp_dir=Path(directory),
                maxsize=2,
            )
            service.speak("你好", "zh", "zh_CN-huayan-medium")
            service.speak("hello", "en", "en_US-lessac-medium")
            self.assertTrue(_wait_until(lambda: len(player.played) == 2))
            self.assertEqual(
                synth.calls,
                [
                    ("你好", "zh", "zh_CN-huayan-medium"),
                    ("hello", "en", "en_US-lessac-medium"),
                ],
            )
            self.assertEqual(
                [synth.outputs[name] for name in player.played], ["你好", "hello"]
            )
            service.close()
            self.assertTrue(synth.closed)
            self.assertGreaterEqual(player.closed, 1)

    def test_failure_reports_error_and_continues(self):
        with tempfile.TemporaryDirectory() as directory:
            synth = FakeSynth(fail={"坏句子"})
            player = FakePlayer()
            errors = []
            service = SpeechService(
                synthesizer=synth,
                player=player,
                temp_dir=Path(directory),
                on_error=errors.append,
            )
            service.speak("坏句子", "zh")
            service.speak("正常句子", "zh")
            self.assertTrue(_wait_until(lambda: len(player.played) == 1))
            self.assertEqual(errors, ["合成失败"])
            self.assertEqual(
                [synth.outputs[name] for name in player.played], ["正常句子"]
            )
            service.close()

    def test_bounded_queue_drops_oldest_pending_job(self):
        with tempfile.TemporaryDirectory() as directory:
            synth = FakeSynth(block_on="第一句")
            player = FakePlayer()
            service = SpeechService(
                synthesizer=synth,
                player=player,
                temp_dir=Path(directory),
                maxsize=2,
            )
            try:
                service.speak("第一句", "zh")
                self.assertTrue(synth.started.wait(timeout=1))
                service.speak("第二句", "zh")
                service.speak("第三句", "zh")
                service.speak("第四句", "zh")
                self.assertEqual(service.dropped, 1)
                synth.release.set()
                self.assertTrue(_wait_until(lambda: len(player.played) == 3))
                played = [synth.outputs[name] for name in player.played]
                self.assertEqual(played, ["第一句", "第三句", "第四句"])
            finally:
                service.close()

    def test_close_stops_pending_playback(self):
        with tempfile.TemporaryDirectory() as directory:
            synth = FakeSynth(block_on="第一句")
            player = FakePlayer()
            service = SpeechService(
                synthesizer=synth,
                player=player,
                temp_dir=Path(directory),
                maxsize=2,
            )
            service.speak("第一句", "zh")
            self.assertTrue(synth.started.wait(timeout=1))
            service.speak("第二句", "zh")
            service.speak("第三句", "zh")
            service.close()
            self.assertEqual(player.played, [])
            self.assertFalse(service._worker.is_alive())


class FakeProcess:
    def __init__(self, command=None, kwargs=None):
        self.command = command
        self.kwargs = kwargs
        self.stdin = io.StringIO()
        self.stdout = io.StringIO("OK\n")
        self.terminated = False

    def poll(self):
        return 0 if self.terminated else None

    def terminate(self):
        self.terminated = True

    def wait(self, timeout=None):
        return 0

    def kill(self):
        self.terminated = True


class SapiProtocolTests(unittest.TestCase):
    def test_request_is_ascii_base64_protocol(self):
        with tempfile.TemporaryDirectory() as directory:
            output = Path(directory) / "voice.wav"
            output.write_bytes(b"\x00" * 100)
            process = FakeProcess()
            synth = WindowsSapiSynthesizer(
                script_path=Path(__file__),
                process_factory=lambda command, **kwargs: process,
            )
            result = synth.synthesize("你好 world", "zh", output)
            self.assertEqual(result, output)
            request = process.stdin.getvalue()
            self.assertTrue(request.isascii())
            self.assertEqual(len(request.strip().split("|")), 3)
            synth.close()
            self.assertTrue(process.terminated)

    def test_request_includes_exact_sapi_voice_when_selected(self):
        with tempfile.TemporaryDirectory() as directory:
            output = Path(directory) / "voice.wav"
            output.write_bytes(b"\x00" * 100)
            process = FakeProcess()
            synth = WindowsSapiSynthesizer(
                script_path=Path(__file__),
                process_factory=lambda command, **kwargs: process,
            )
            synth.synthesize(
                "你好",
                "zh",
                output,
                voice="sapi:Microsoft Huihui",
            )
            parts = process.stdin.getvalue().strip().split("|")
            self.assertEqual(len(parts), 4)
            self.assertEqual(
                base64.b64decode(parts[3]).decode("utf-8"),
                "Microsoft Huihui",
            )
            synth.close()


class FakeStream:
    def __init__(self, **kwargs):
        self.kwargs = kwargs
        self.writes = []
        self.stopped = False
        self.closed = False

    def write(self, data):
        self.writes.append(data)

    def stop_stream(self):
        self.stopped = True

    def close(self):
        self.closed = True


class FakeAudio:
    def __init__(
        self,
        reject_rates=(),
        default_rate=48000,
        reject_channels=(),
        max_channels=2,
        name="Headphones",
    ):
        self.stream = None
        self.terminated = False
        self.reject_rates = set(reject_rates)
        self.reject_channels = set(reject_channels)
        self.default_rate = default_rate
        self.max_channels = max_channels
        self.name = name

    def get_format_from_width(self, width):
        return width

    def open(self, **kwargs):
        if kwargs["channels"] in self.reject_channels:
            raise OSError("invalid number of channels")
        if kwargs["rate"] in self.reject_rates:
            raise OSError("Invalid sample rate")
        self.stream = FakeStream(**kwargs)
        return self.stream

    def get_device_info_by_index(self, _index):
        return self.get_default_output_device_info()

    def get_default_output_device_info(self):
        return {
            "name": self.name,
            "defaultSampleRate": self.default_rate,
            "maxOutputChannels": self.max_channels,
        }

    def terminate(self):
        self.terminated = True


class AudioOutputPlayerTests(unittest.TestCase):
    def test_plays_wav_to_selected_device_and_releases_stream(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "sample.wav"
            _write_wav(path, frames=8)
            raw = b"\x00\x00" * 8
            audio = FakeAudio()
            player = AudioOutputPlayer(
                frames_per_buffer=4, audio_factory=lambda: audio
            )
            player.play_wav(path, device_index=7)
            self.assertEqual(audio.stream.kwargs["output_device_index"], 7)
            self.assertEqual(b"".join(audio.stream.writes), raw)
            player.close()
            self.assertTrue(audio.stream.stopped)
            self.assertTrue(audio.stream.closed)
            self.assertTrue(audio.terminated)

    def test_vb_cable_uses_native_stereo_even_when_mono_is_supported(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "sample.wav"
            samples = np.array([0, 1000, 2000, 1000, 0, -1000, -2000, -1000], dtype="<i2")
            with wave.open(str(path), "wb") as output:
                output.setparams((1, 2, 24000, 0, "NONE", "not compressed"))
                output.writeframes(samples.tobytes())
            audio = FakeAudio(name="CABLE Input (VB-Audio Virtual Cable)")
            player = AudioOutputPlayer(frames_per_buffer=4, audio_factory=lambda: audio)
            try:
                player.play_wav(path, device_index=7)
                self.assertEqual(audio.stream.kwargs["channels"], 2)
                self.assertEqual(audio.stream.kwargs["rate"], 48000)
                stereo = np.frombuffer(b"".join(audio.stream.writes), dtype="<i2").reshape(-1, 2)
                self.assertEqual(len(stereo), len(samples) * 2)
                self.assertTrue(np.any(stereo))
                np.testing.assert_array_equal(stereo[:, 0], stereo[:, 1])
            finally:
                player.close()

    def test_resamples_when_output_device_rejects_source_rate(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "sample.wav"
            _write_wav(path, frames=8)
            audio = FakeAudio(reject_rates={22050}, default_rate=48000)
            player = AudioOutputPlayer(
                frames_per_buffer=4, audio_factory=lambda: audio
            )
            player.play_wav(path, device_index=7)
            self.assertEqual(audio.stream.kwargs["rate"], 48000)
            written = b"".join(audio.stream.writes)
            self.assertEqual(len(written), round(8 * 48000 / 22050) * 2)
            stream_object = audio.stream
            player.play_wav(path, device_index=7)
            self.assertIs(audio.stream, stream_object)
            player.close()
            self.assertTrue(audio.terminated)

    def test_upmixes_mono_wav_for_stereo_only_device(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "sample.wav"
            _write_wav(path, frames=8)
            audio = FakeAudio(
                reject_rates={22050},
                reject_channels={1},
                default_rate=48000,
                max_channels=2,
            )
            player = AudioOutputPlayer(
                frames_per_buffer=4, audio_factory=lambda: audio
            )
            player.play_wav(path, device_index=7)
            self.assertEqual(audio.stream.kwargs["channels"], 2)
            self.assertEqual(audio.stream.kwargs["rate"], 48000)
            written = b"".join(audio.stream.writes)
            self.assertEqual(len(written), round(8 * 48000 / 22050) * 4)
            player.close()

    def test_bandlimited_resampling_removes_high_frequency_images(self):
        source_rate = 24000
        output_rate = 48000
        t = np.arange(source_rate, dtype=np.float64) / source_rate
        samples = np.rint(
            np.sin(2 * np.pi * 4000 * t) * 16000
        ).astype("<i2")
        resampled = AudioOutputPlayer._resample_bandlimited(
            samples.reshape(-1, 1).astype(np.float64),
            output_rate,
            source_rate,
        )
        self.assertEqual(resampled.shape[0], source_rate * 2)
        spectrum = np.abs(np.fft.rfft(resampled[:, 0]))
        frequencies = np.fft.rfftfreq(
            resampled.shape[0], 1 / output_rate
        )
        mirrored = np.sum(
            spectrum[
                (frequencies >= 20000) & (frequencies <= 24000)
            ]
            ** 2
        )
        fundamental = np.sum(
            spectrum[
                (frequencies >= 3900) & (frequencies <= 4100)
            ]
            ** 2
        )
        self.assertLess(mirrored / max(fundamental, 1.0), 1e-8)


if __name__ == "__main__":
    unittest.main()
