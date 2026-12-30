import threading
import unittest
from unittest import mock
import sys
from pathlib import Path
from types import SimpleNamespace

import numpy as np

from pipeline.realtime import (
    BoundedSegmentQueue,
    RealtimeEngine,
    SpeechSegmenter,
    _filter_whisper_segments,
    _is_hallucination_text,
    load_local_whisper_model,
)


def _tone(seconds: float, rate: int = 16000, freq: float = 440.0, amp: float = 0.2) -> bytes:
    t = np.arange(int(rate * seconds)) / rate
    return (amp * np.sin(2 * np.pi * freq * t)).astype(np.float32).tobytes()


def _silence(seconds: float, rate: int = 16000) -> bytes:
    return np.zeros(int(rate * seconds), dtype=np.float32).tobytes()


class _FakeSegment:
    def __init__(self, text: str):
        self.text = text


class _FakeInfo:
    language = "en"
    language_probability = 1.0


class _FakeModel:
    def __init__(self, text: str = "Hello world"):
        self.text = text

    def transcribe(self, audio, **kwargs):
        return iter([_FakeSegment(self.text)]), _FakeInfo()


class _BlockingModel(_FakeModel):
    def __init__(self):
        super().__init__()
        self.started = threading.Event()
        self.release = threading.Event()

    def transcribe(self, audio, **kwargs):
        self.started.set()
        self.release.wait(timeout=2)
        return super().transcribe(audio, **kwargs)


class _BrokenCudaModel:
    def __init__(self, model_name, **kwargs):
        self.kwargs = kwargs

    def transcribe(self, audio, **kwargs):
        if self.kwargs.get("device") == "cuda":
            raise RuntimeError("Library cublas64_12.dll is not found")
        return iter([_FakeSegment("")]), _FakeInfo()


class _FakeProvider:
    def translate(self, text: str, from_code: str, to_code: str) -> str:
        return {"Hello world": "你好世界"}.get(text, f"{text}!")


class SpeechSegmenterTests(unittest.TestCase):
    def test_emits_one_segment_for_tone_between_silence(self) -> None:
        segmenter = SpeechSegmenter()
        data = _silence(0.2) + _tone(0.6) + _silence(0.9)
        segments = segmenter.feed(data) + segmenter.flush()
        self.assertEqual(len(segments), 1)
        duration = len(segments[0]) / 4 / 16000
        self.assertGreaterEqual(duration, 0.5)
        self.assertLessEqual(duration, 1.7)

    def test_pure_silence_produces_no_segment(self) -> None:
        segmenter = SpeechSegmenter()
        self.assertEqual(segmenter.feed(_silence(1.0)) + segmenter.flush(), [])

    def test_adaptive_noise_floor_raises_effective_threshold_and_resets(self) -> None:
        segmenter = SpeechSegmenter(
            rms_threshold=0.015,
            min_speech_ms=150,
            silence_ms=300,
            pre_roll_ms=0,
            adaptive_noise=True,
            noise_floor_multiplier=3.0,
            noise_floor_alpha=0.2,
            max_rms_threshold=0.08,
        )
        self.assertAlmostEqual(segmenter.effective_threshold, 0.015)

        # Feed non-speech hum below initial 0.015 threshold (amp=0.018 -> RMS ~ 0.0127)
        segmenter.feed(_tone(0.6, amp=0.018))
        elevated = segmenter.effective_threshold
        self.assertGreater(elevated, 0.03)
        self.assertLessEqual(elevated, 0.08)

        # Slightly louder noise (amp=0.03 -> RMS ~ 0.021 > 0.015) stays below elevated threshold
        self.assertEqual(segmenter.feed(_tone(0.4, amp=0.03)) + segmenter.flush(), [])

        # Real speech (amp=0.2 -> RMS ~ 0.141) still triggers segmentation cleanly
        segments = segmenter.feed(_tone(0.4, amp=0.2) + _silence(0.4))
        self.assertEqual(len(segments), 1)

        # Reset clears learned noise floor
        segmenter.reset()
        self.assertAlmostEqual(segmenter.effective_threshold, 0.015)

    def test_adaptive_noise_caps_at_max_rms_threshold_and_can_disable(self) -> None:
        capped = SpeechSegmenter(
            rms_threshold=0.04,
            noise_floor_multiplier=4.0,
            max_rms_threshold=0.08,
        )
        capped.feed(_tone(1.5, amp=0.045))  # RMS ~ 0.0318 < 0.04, converges smoothly
        self.assertAlmostEqual(capped.effective_threshold, 0.08)

        fixed = SpeechSegmenter(rms_threshold=0.015, adaptive_noise=False)
        fixed.feed(_tone(0.5, amp=0.018))
        self.assertAlmostEqual(fixed.effective_threshold, 0.015)
        self.assertEqual(fixed._noise_floor, 0.0)


class BoundedQueueTests(unittest.TestCase):
    def test_drops_oldest_when_full(self) -> None:
        bounded = BoundedSegmentQueue(maxsize=2)
        bounded.put(0.0, b"1")
        bounded.put(1.0, b"2")
        bounded.put(2.0, b"3")
        self.assertEqual(bounded.dropped, 1)
        self.assertEqual(bounded.get(timeout=0.1), (1.0, b"2"))
        self.assertEqual(bounded.get(timeout=0.1), (2.0, b"3"))


class RealtimeEngineTests(unittest.TestCase):
    def test_auto_device_falls_back_to_cpu_when_gpu_inference_fails(self):
        fake_module = SimpleNamespace(WhisperModel=_BrokenCudaModel)
        with mock.patch.dict(sys.modules, {"faster_whisper": fake_module}):
            model = load_local_whisper_model(
                "small", Path("models/whisper"), device="auto"
            )
        self.assertEqual(model._resolved_device, "CPU")
        self.assertEqual(model.kwargs["device"], "cpu")

    def test_run_chunks_emits_translated_subtitle(self) -> None:
        events = []
        engine = RealtimeEngine(
            model=_FakeModel(),
            provider=_FakeProvider(),
            source_language="en",
            target_language="zh",
            on_subtitle=events.append,
            segmenter=SpeechSegmenter(silence_ms=300, min_speech_ms=150, pre_roll_ms=0),
        )
        chunk = _silence(0.1) + _tone(0.4) + _silence(0.6)
        results = engine.run_chunks([chunk])
        self.assertEqual(len(events), 1)
        self.assertEqual(results[0].original, "Hello world")
        self.assertEqual(results[0].translated, "你好世界")

    def test_should_pause_skips_capture_and_resumes(self):
        paused = {"value": True}
        events = []
        engine = RealtimeEngine(
            model=_FakeModel(),
            provider=_FakeProvider(),
            source_language="en",
            target_language="zh",
            on_subtitle=events.append,
            segmenter=SpeechSegmenter(silence_ms=300, min_speech_ms=150, pre_roll_ms=0),
            should_pause=lambda: paused["value"],
        )
        chunk = _silence(0.1) + _tone(0.4) + _silence(0.6)
        engine.run_chunks([chunk])
        self.assertEqual(events, [])

        paused["value"] = False
        results = engine.run_chunks([chunk])
        self.assertEqual(len(events), 1)
        self.assertEqual(results[0].translated, "你好世界")

    def test_flush_and_pause_emits_current_utterance_then_ignores_audio(self):
        events = []
        engine = RealtimeEngine(
            model=_FakeModel(),
            provider=_FakeProvider(),
            source_language="en",
            target_language="zh",
            on_subtitle=events.append,
            segmenter=SpeechSegmenter(silence_ms=300, min_speech_ms=150, pre_roll_ms=0),
        )

        def push_to_talk_chunks():
            yield _silence(0.1) + _tone(0.4)
            engine.flush_and_pause()
            yield _tone(0.5)

        engine.run_chunks(push_to_talk_chunks())
        self.assertEqual(len(events), 1)
        self.assertEqual(events[0].translated, "你好世界")

    def test_stop_cancels_inflight_subtitle(self):
        model = _BlockingModel()
        events = []
        engine = RealtimeEngine(
            model=model,
            provider=_FakeProvider(),
            source_language="en",
            target_language="zh",
            on_subtitle=events.append,
            segmenter=SpeechSegmenter(silence_ms=300, min_speech_ms=150, pre_roll_ms=0),
        )
        chunk = _silence(0.1) + _tone(0.4) + _silence(0.6)
        worker = threading.Thread(target=engine.run_chunks, args=([chunk],))
        worker.start()
        self.assertTrue(model.started.wait(timeout=1))
        engine.stop()
        model.release.set()
        worker.join(timeout=2)
        self.assertFalse(worker.is_alive())
        self.assertEqual(events, [])

    def test_original_text_event_fires_before_translation(self):
        events = []
        engine = RealtimeEngine(
            model=_FakeModel(),
            provider=_FakeProvider(),
            source_language="en",
            target_language="zh",
            on_original=lambda text: events.append(("original", text)),
            on_subtitle=lambda event: events.append(("subtitle", event.translated)),
            segmenter=SpeechSegmenter(silence_ms=300, min_speech_ms=150, pre_roll_ms=0),
        )
        chunk = _silence(0.1) + _tone(0.4) + _silence(0.6)
        engine.run_chunks([chunk])
        self.assertEqual(
            events,
            [("original", "Hello world"), ("subtitle", "你好世界")],
        )

    def test_hallucination_phrases_and_metrics_are_filtered(self):
        for phrase in (
            "",
            "   ",
            "...",
            "—",
            "♪ ♪",
            "Thank you for watching!",
            "Thanks for watching.",
            "Please subscribe",
            "[blank_audio]",
            "(silence)",
            "[Music]",
            "字幕由 Amara.org 社区提供",
            "请不吝点赞 订阅 转发",
            "谢谢观看！",
            "ご視聴ありがとうございました。",
        ):
            self.assertTrue(_is_hallucination_text(phrase), msg=f"Expected hallucination: {phrase!r}")

        for dialogue in (
            "Hello world",
            "Thank you!",
            "Thank you for watching my back!",
            "Silence!",
            "Attack objective B, 3 2 1!",
            "小心身后！",
        ):
            self.assertFalse(_is_hallucination_text(dialogue), msg=f"False positive on: {dialogue!r}")

        low_conf_no_speech = SimpleNamespace(
            text="Hello there", no_speech_prob=0.82, avg_logprob=-1.3, compression_ratio=1.2
        )
        high_conf_despite_prob = SimpleNamespace(
            text="Cover me!", no_speech_prob=0.82, avg_logprob=-0.4, compression_ratio=1.2
        )
        repetitive_garbage = SimpleNamespace(
            text="Go go go go go", no_speech_prob=0.1, avg_logprob=-0.5, compression_ratio=2.8
        )
        kept = _filter_whisper_segments(
            [low_conf_no_speech, high_conf_despite_prob, repetitive_garbage]
        )
        self.assertEqual([seg.text for seg in kept], ["Cover me!"])

    def test_process_segment_drops_hallucinations_without_callbacks_or_translation(self):
        originals = []
        translate_calls = []

        class _CountingProvider:
            def translate(self, text: str, from_code: str, to_code: str) -> str:
                translate_calls.append(text)
                return f"译:{text}"

        class _CustomSegmentModel:
            def __init__(self, segments):
                self._segments = segments

            def transcribe(self, audio, **kwargs):
                return iter(self._segments), _FakeInfo()

        pcm = _tone(0.4)
        for bad_segments in (
            [_FakeSegment("Thank you for watching.")],
            [_FakeSegment("字幕由索兰娅志愿翻译")],
            [SimpleNamespace(text="Ghost voice", no_speech_prob=0.9, avg_logprob=-1.4)],
            [SimpleNamespace(text="Loop loop loop", compression_ratio=3.1)],
        ):
            engine = RealtimeEngine(
                model=_CustomSegmentModel(bad_segments),
                provider=_CountingProvider(),
                source_language="en",
                target_language="zh",
                on_original=originals.append,
            )
            self.assertIsNone(engine.process_segment(pcm, 1.0))

        self.assertEqual(originals, [])
        self.assertEqual(translate_calls, [])

        good_engine = RealtimeEngine(
            model=_CustomSegmentModel([_FakeSegment("Thank you for watching my back!")]),
            provider=_CountingProvider(),
            source_language="en",
            target_language="zh",
            on_original=originals.append,
        )
        event = good_engine.process_segment(pcm, 2.0)
        self.assertIsNotNone(event)
        self.assertEqual(originals, ["Thank you for watching my back!"])
        self.assertEqual(translate_calls, ["Thank you for watching my back!"])


if __name__ == "__main__":
    unittest.main()
