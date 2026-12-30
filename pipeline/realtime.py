"""Real-time pipeline: audio capture -> VAD segmentation -> ASR -> translation."""

from __future__ import annotations

import os
import queue
import re
import sys
import threading
import time
import unicodedata
from collections import deque
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Iterable

import numpy as np

from audio.noise import MicrophoneNoiseReducer
from audio.microphone import (
    open_microphone_stream,
    resample_to_mono,
    signal_level,
)
from pipeline.asr import configure_model_cache

SAMPLE_RATE = 16000
AUDIO_BLOCK_FRAMES = 480  # 30 ms at 16 kHz, keeps VAD reaction quick.
_CUDA_DLL_HANDLES: list[Any] = []
_CUDA_DLL_PATHS: set[str] = set()

_BRACKETED_TAG_RE = re.compile(
    r"^(?:\[([^\]]+)\]|\(([^\)]+)\)|【([^】]+)】|（([^）]+)）)$"
)
_BRACKETED_HALLUCINATION_TAGS = frozenset(
    {
        "blank_audio",
        "blank audio",
        "silence",
        "music",
        "applause",
        "laughter",
        "noise",
        "inaudible",
        "静音",
        "音乐",
        "空白音频",
        "掌声",
        "笑声",
    }
)
_HALLUCINATION_PHRASES = frozenset(
    {
        "thank you for watching",
        "thanks for watching",
        "thank you very much for watching",
        "thank you so much for watching",
        "thank you for watching this video",
        "thanks for watching this video",
        "please subscribe",
        "like and subscribe",
        "please like and subscribe",
        "don't forget to subscribe",
        "subscribe",
        "subscribe to my channel",
        "subtitles by",
        "amara.org",
        "blank audio",
        "blank_audio",
        "请不吝点赞",
        "请不吝点赞 订阅 转发 打赏支持明镜与点点栏目",
        "请不吝点赞订阅转发打赏支持明镜与点点栏目",
        "谢谢观看",
        "感谢观看",
        "谢谢收看",
        "感谢收看",
        "谢谢大家观看",
        "感谢大家的观看",
        "ご視聴ありがとうございました",
        "ご視聴ありがとうございます",
        "チャンネル登録お願いします",
        "시청해 주셔서 감사합니다",
    }
)
_HALLUCINATION_PREFIXES = (
    "字幕由",
    "subtitles by ",
    "captions by ",
    "transcribed by ",
    "请不吝点赞",
)


def _strip_outer_non_alnum(text: str) -> str:
    start = 0
    end = len(text)
    while start < end and unicodedata.category(text[start])[0] not in ("L", "N"):
        start += 1
    while end > start and unicodedata.category(text[end - 1])[0] not in ("L", "N"):
        end -= 1
    return text[start:end]


def _is_single_hallucination(clause: str) -> bool:
    stripped = clause.strip()
    if not stripped:
        return True
    trimmed_tag = stripped.strip(" \t\r\n.,!?;:。，！？；：…")
    tag_match = _BRACKETED_TAG_RE.match(trimmed_tag)
    if tag_match:
        inner = next((g for g in tag_match.groups() if g is not None), "")
        inner_norm = re.sub(r"\s+", " ", inner.strip().lower())
        if inner_norm in _BRACKETED_HALLUCINATION_TAGS:
            return True
    if not any(unicodedata.category(ch)[0] in ("L", "N") for ch in stripped):
        return True
    normalized = re.sub(r"\s+", " ", _strip_outer_non_alnum(stripped).lower())
    if not normalized:
        return True
    if normalized in _HALLUCINATION_PHRASES:
        return True
    if normalized.startswith(_HALLUCINATION_PREFIXES):
        return True
    if "amara.org" in normalized:
        return True
    return False


def _is_hallucination_text(text: str) -> bool:
    if not text or not text.strip():
        return True
    if _is_single_hallucination(text):
        return True
    clauses = [c.strip() for c in re.split(r"[.!?。！？]+", text) if c and c.strip()]
    if len(clauses) > 1 and all(_is_single_hallucination(c) for c in clauses):
        return True
    return False


def _filter_whisper_segments(segments: Iterable[Any]) -> list[Any]:
    kept: list[Any] = []
    for seg in segments:
        raw_text = getattr(seg, "text", None)
        if not raw_text or not str(raw_text).strip():
            continue
        no_speech_prob = getattr(seg, "no_speech_prob", None)
        avg_logprob = getattr(seg, "avg_logprob", None)
        if (
            no_speech_prob is not None
            and avg_logprob is not None
            and float(no_speech_prob) >= 0.75
            and float(avg_logprob) < -1.0
        ):
            continue
        compression_ratio = getattr(seg, "compression_ratio", None)
        if compression_ratio is not None and float(compression_ratio) > 2.4:
            continue
        if _is_hallucination_text(str(raw_text)):
            continue
        kept.append(seg)
    return kept


@dataclass(frozen=True)
class SubtitleEvent:
    session_time: float
    duration: float
    original: str
    translated: str
    asr_seconds: float
    translate_seconds: float


class SpeechSegmenter:
    """Simple energy VAD: cut speech when a silence gap or max length is reached."""

    def __init__(
        self,
        sample_rate: int = SAMPLE_RATE,
        frame_ms: int = 30,
        rms_threshold: float = 0.015,
        min_speech_ms: int = 300,
        silence_ms: int = 400,
        max_segment_ms: int = 8000,
        pre_roll_ms: int = 180,
        adaptive_noise: bool = True,
        noise_floor_multiplier: float = 3.0,
        noise_floor_alpha: float = 0.05,
        max_rms_threshold: float = 0.08,
    ):
        self.sample_rate = sample_rate
        self.frame_samples = max(1, int(sample_rate * frame_ms / 1000))
        self.frame_bytes = self.frame_samples * 4  # float32 mono
        self.frame_ms = frame_ms
        self.rms_threshold = rms_threshold
        self.min_speech_frames = max(1, int(min_speech_ms / frame_ms))
        self.silence_frames_limit = max(1, int(silence_ms / frame_ms))
        self.max_segment_frames = max(1, int(max_segment_ms / frame_ms))
        self.pre_roll_frames = max(0, int(pre_roll_ms / frame_ms))
        self.adaptive_noise = adaptive_noise
        self.noise_floor_multiplier = noise_floor_multiplier
        self.noise_floor_alpha = noise_floor_alpha
        self.max_rms_threshold = max_rms_threshold
        self.reset()

    @property
    def effective_threshold(self) -> float:
        if self.adaptive_noise and self._noise_floor > 0.0:
            return float(
                max(
                    self.rms_threshold,
                    min(
                        self.max_rms_threshold,
                        self._noise_floor * self.noise_floor_multiplier,
                    ),
                )
            )
        return float(self.rms_threshold)

    def reset(self) -> None:
        self._leftover = b""
        self._preroll: deque[bytes] = deque(maxlen=self.pre_roll_frames)
        self._frames: list[bytes] = []
        self._speech_frames = 0
        self._silence_frames = 0
        self._in_speech = False
        self._noise_floor = 0.0

    def feed(self, pcm: bytes) -> list[bytes]:
        """Consume float32 mono PCM bytes and return any completed segments."""

        if not pcm:
            return []
        buf = self._leftover + pcm
        full = (len(buf) // self.frame_bytes) * self.frame_bytes
        self._leftover = buf[full:]
        segments: list[bytes] = []
        for offset in range(0, full, self.frame_bytes):
            frame = buf[offset : offset + self.frame_bytes]
            samples = np.frombuffer(frame, dtype=np.float32)
            rms = float(np.sqrt(np.mean(samples * samples))) if samples.size else 0.0
            threshold = self.effective_threshold
            speech = rms >= threshold
            if not self._in_speech:
                if speech:
                    self._in_speech = True
                    self._frames = list(self._preroll)
                    self._frames.append(frame)
                    self._speech_frames = 1
                    self._silence_frames = 0
                else:
                    self._preroll.append(frame)
                    if self.adaptive_noise:
                        alpha = self.noise_floor_alpha
                        self._noise_floor = (
                            alpha * rms + (1.0 - alpha) * self._noise_floor
                        )
            else:
                self._frames.append(frame)
                if speech:
                    self._speech_frames += 1
                    self._silence_frames = 0
                else:
                    self._silence_frames += 1
                if (
                    self._silence_frames >= self.silence_frames_limit
                    or len(self._frames) >= self.max_segment_frames
                ):
                    segment = self._finish()
                    if segment:
                        segments.append(segment)
        return segments

    def flush(self) -> list[bytes]:
        if not self._in_speech:
            return []
        segment = self._finish()
        return [segment] if segment else []

    def _finish(self) -> bytes | None:
        frames = self._frames
        speech_frames = self._speech_frames
        self._frames = []
        self._speech_frames = 0
        self._silence_frames = 0
        self._in_speech = False
        self._preroll.clear()
        if speech_frames >= self.min_speech_frames and frames:
            return b"".join(frames)
        return None


class BoundedSegmentQueue:
    """Bounded queue that drops the oldest segment when the consumer falls behind."""

    def __init__(self, maxsize: int = 2):
        if maxsize < 1:
            raise ValueError("队列容量必须大于 0")
        self.maxsize = maxsize
        self._queue: queue.Queue[tuple[float, bytes]] = queue.Queue(maxsize=maxsize)
        self.dropped = 0
        self._lock = threading.Lock()

    def put(self, session_time: float, segment: bytes) -> None:
        try:
            self._queue.put_nowait((session_time, segment))
            return
        except queue.Full:
            pass
        try:
            self._queue.get_nowait()
            with self._lock:
                self.dropped += 1
        except queue.Empty:
            pass
        try:
            self._queue.put_nowait((session_time, segment))
        except queue.Full:
            with self._lock:
                self.dropped += 1

    def get(self, timeout: float) -> tuple[float, bytes]:
        return self._queue.get(timeout=timeout)

    def qsize(self) -> int:
        return self._queue.qsize()


def load_local_whisper_model(
    model_name: str,
    model_dir: Path,
    device: str = "cpu",
    compute_type: str = "int8",
) -> Any:
    configure_model_cache(model_dir)
    configure_cuda_dll_paths()
    from faster_whisper import WhisperModel

    if device == "auto":
        try:
            model = WhisperModel(
                model_name,
                device="cuda",
                compute_type="float16",
                download_root=str(model_dir),
                local_files_only=True,
            )
            _probe_whisper_model(model)
            setattr(model, "_resolved_device", "GPU")
            return model
        except Exception:
            model = WhisperModel(
                model_name,
                device="cpu",
                compute_type="int8",
                download_root=str(model_dir),
                local_files_only=True,
            )
            setattr(model, "_resolved_device", "CPU")
            return model
    model = WhisperModel(
        model_name,
        device=device,
        compute_type=compute_type,
        download_root=str(model_dir),
        local_files_only=True,
    )
    setattr(model, "_resolved_device", device.upper())
    return model


def _probe_whisper_model(model: Any) -> None:
    """Run one tiny encode so missing CUDA libraries fall back before capture."""

    segments, _info = model.transcribe(
        np.zeros(1600, dtype=np.float32),
        language="en",
        beam_size=1,
        vad_filter=False,
        without_timestamps=True,
        condition_on_previous_text=False,
    )
    for _segment in segments:
        pass


def configure_cuda_dll_paths() -> list[str]:
    """Expose CUDA libraries installed inside the project venv on Windows."""

    if sys.platform != "win32":
        return []
    roots = {
        Path(sys.prefix) / "Lib" / "site-packages" / "nvidia",
        Path(__file__).resolve().parents[1] / ".venv" / "Lib" / "site-packages" / "nvidia",
    }
    found: list[str] = []
    for root in roots:
        if not root.is_dir():
            continue
        for bin_dir in sorted(root.glob("*/bin")):
            path = str(bin_dir)
            if path in found or path in _CUDA_DLL_PATHS:
                continue
            found.append(path)
            _CUDA_DLL_PATHS.add(path)
            try:
                _CUDA_DLL_HANDLES.append(os.add_dll_directory(path))
            except (AttributeError, OSError):
                pass
            current_path = os.environ.get("PATH", "")
            if path not in current_path.split(os.pathsep):
                os.environ["PATH"] = path + os.pathsep + current_path
    return found


class RealtimeEngine:
    """Capture audio and emit subtitle events as speech segments complete."""

    def __init__(
        self,
        model: Any,
        provider: Any,
        source_language: str | None,
        target_language: str,
        sample_rate: int = SAMPLE_RATE,
        max_queue: int = 2,
        on_subtitle: Callable[[SubtitleEvent], None] | None = None,
        on_original: Callable[[str], None] | None = None,
        on_level: Callable[[float], None] | None = None,
        on_status: Callable[[str], None] | None = None,
        segmenter: SpeechSegmenter | None = None,
        should_pause: Callable[[], bool] | None = None,
    ):
        self.model = model
        self.provider = provider
        self.source_language = source_language
        self.target_language = target_language
        self.sample_rate = sample_rate
        self.queue = BoundedSegmentQueue(max_queue)
        self.segmenter = segmenter or SpeechSegmenter(sample_rate=sample_rate)
        self._noise_reducer = MicrophoneNoiseReducer(sample_rate=sample_rate)
        self.on_subtitle = on_subtitle
        self.on_original = on_original
        self.on_level = on_level
        self.on_status = on_status
        self.should_pause = should_pause
        self._stop = threading.Event()
        self._cancelled = threading.Event()
        self._paused = threading.Event()
        self._flush_requested = threading.Event()
        self._results: list[SubtitleEvent] = []
        self._results_lock = threading.Lock()
        self._session_start = 0.0

    def pause(self) -> None:
        self._paused.set()

    def resume(self) -> None:
        self._paused.clear()

    def flush_and_pause(self) -> None:
        """Close the current utterance and stop feeding audio until resumed."""

        self._paused.set()
        self._flush_requested.set()

    def stop(self) -> None:
        self._cancelled.set()
        self._stop.set()

    def process_segment(self, segment: bytes, session_time: float) -> SubtitleEvent | None:
        audio = np.frombuffer(segment, dtype=np.float32)
        if audio.size == 0:
            return None
        started = time.perf_counter()
        transcription_options: dict[str, Any] = {
            "language": self.source_language or None,
            "beam_size": 1,
            # SpeechSegmenter already removes silence; avoid double VAD.
            "vad_filter": False,
            "without_timestamps": True,
            "condition_on_previous_text": False,
        }
        segments, info = self.model.transcribe(
            audio,
            **transcription_options,
        )
        valid_segments = _filter_whisper_segments(segments)
        text = " ".join(
            part.text.strip()
            for part in valid_segments
            if getattr(part, "text", None) and part.text.strip()
        ).strip()
        asr_seconds = time.perf_counter() - started
        if not text or _is_hallucination_text(text):
            return None
        if self.on_original is not None:
            self.on_original(text)
        source_code = self.source_language or getattr(info, "language", None) or "en"
        started = time.perf_counter()
        translated = self.provider.translate(text, source_code, self.target_language)
        translate_seconds = time.perf_counter() - started
        return SubtitleEvent(
            session_time=session_time,
            duration=len(audio) / self.sample_rate,
            original=text,
            translated=translated,
            asr_seconds=asr_seconds,
            translate_seconds=translate_seconds,
        )

    def _worker_loop(self) -> None:
        while True:
            try:
                session_time, segment = self.queue.get(timeout=0.1)
            except queue.Empty:
                if self._stop.is_set():
                    return
                continue
            if self._cancelled.is_set():
                return
            try:
                event = self.process_segment(segment, session_time)
            except Exception as exc:  # keep the worker alive on one bad segment
                if self._cancelled.is_set():
                    return
                if self.on_status:
                    self.on_status(f"处理失败: {exc}")
                continue
            if event and not self._cancelled.is_set():
                with self._results_lock:
                    self._results.append(event)
                if self.on_subtitle:
                    self.on_subtitle(event)

    def _begin(self, start_paused: bool = False) -> threading.Thread:
        self._stop.clear()
        self._cancelled.clear()
        if start_paused:
            self._paused.set()
        else:
            self._paused.clear()
        self._flush_requested.clear()
        self.segmenter.reset()
        self._noise_reducer.reset()
        with self._results_lock:
            self._results.clear()
        self._session_start = time.perf_counter()
        worker = threading.Thread(target=self._worker_loop, daemon=True)
        worker.start()
        return worker

    def _finish(self, worker: threading.Thread) -> list[SubtitleEvent]:
        if (
            not self._cancelled.is_set()
            and not self._paused.is_set()
            and not (self.should_pause is not None and self.should_pause())
        ):
            for segment in self.segmenter.flush():
                self.queue.put(time.perf_counter() - self._session_start, segment)
        self._stop.set()
        worker.join(timeout=15)
        with self._results_lock:
            return list(self._results)

    def _feed(self, chunk: bytes) -> None:
        for segment in self.segmenter.feed(chunk):
            self.queue.put(time.perf_counter() - self._session_start, segment)

    def _flush_requested_segment(self) -> None:
        if not self._flush_requested.is_set():
            return
        self._flush_requested.clear()
        for segment in self.segmenter.flush():
            self.queue.put(time.perf_counter() - self._session_start, segment)

    def run_stream(self, target: Any, duration: float | None = None) -> list[SubtitleEvent]:
        import capture_system_or_process_audio as cspa

        worker = self._begin()
        deadline = time.perf_counter() + duration if duration else None
        converter = cspa.OutputConverter(
            rate=self.sample_rate,
            channels=1,
            sample_format=cspa.SampleType.F32,
        )
        try:
            with cspa.capture(
                target, output_converter=converter, silence_on_idle=True
            ) as stream:
                while not self._stop.is_set():
                    if deadline is not None and time.perf_counter() >= deadline:
                        break
                    outcome = stream.read(frames=AUDIO_BLOCK_FRAMES, timeout_ms=60)
                    self._flush_requested_segment()
                    if self._paused.is_set() or (
                        self.should_pause is not None and self.should_pause()
                    ):
                        self.segmenter.reset()
                        self._noise_reducer.reset()
                        continue
                    for block in outcome.blocks:
                        data = block.to_bytes()
                        if data:
                            self._feed(data)
        finally:
            results = self._finish(worker)
        return results

    def run_chunks(self, chunks: Iterable[bytes]) -> list[SubtitleEvent]:
        worker = self._begin()
        try:
            for chunk in chunks:
                if self._stop.is_set():
                    break
                self._flush_requested_segment()
                if self._paused.is_set() or (
                    self.should_pause is not None and self.should_pause()
                ):
                    self.segmenter.reset()
                    self._noise_reducer.reset()
                    continue
                self._feed(chunk)
        finally:
            results = self._finish(worker)
        return results

    def run_microphone(
        self, device_index: int | None = None, start_paused: bool = False
    ) -> list[SubtitleEvent]:
        """Run the pipeline from a device-native mic stream resampled to 16 kHz."""
        import pyaudiowpatch as pyaudio

        worker = self._begin(start_paused=start_paused)
        audio = pyaudio.PyAudio()
        stream = None
        try:
            stream, mic_format = open_microphone_stream(
                pyaudio, audio, device_index
            )
            while not self._stop.is_set():
                data = stream.read(
                    mic_format.frames_per_buffer,
                    exception_on_overflow=False,
                )
                self._flush_requested_segment()
                if self._paused.is_set():
                    self.segmenter.reset()
                    self._noise_reducer.reset()
                    continue
                samples = resample_to_mono(
                    data,
                    mic_format.channels,
                    mic_format.sample_rate,
                    self.sample_rate,
                )
                if samples.size == 0:
                    continue
                samples = self._noise_reducer.process(samples)
                level = signal_level(samples)
                if self.on_level is not None:
                    self.on_level(level)
                self._feed(samples.tobytes())
        finally:
            if stream is not None:
                stream.stop_stream()
                stream.close()
            audio.terminate()
            results = self._finish(worker)
        return results
