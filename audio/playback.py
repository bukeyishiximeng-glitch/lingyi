"""Play PCM WAV files through a selected PortAudio output device."""

from __future__ import annotations

import wave
from pathlib import Path
from typing import Any, Callable

import numpy as np


class AudioOutputPlayer:
    """Reuse one output stream while the format and device remain unchanged."""

    def __init__(
        self,
        frames_per_buffer: int = 1024,
        audio_factory: Callable[[], Any] | None = None,
    ):
        self.frames_per_buffer = max(1, frames_per_buffer)
        self._audio_factory = audio_factory
        self._audio: Any = None
        self._stream: Any = None
        self._stream_key: tuple[int, int, int, int | None] | None = None
        self._output_rate: int | None = None
        self._output_channels: int | None = None

    def _new_audio(self) -> Any:
        if self._audio_factory is not None:
            return self._audio_factory()
        import pyaudiowpatch as pyaudio

        return pyaudio.PyAudio()

    def _open_stream_object(
        self,
        audio: Any,
        *,
        channels: int,
        sample_width: int,
        sample_rate: int,
        device_index: int | None,
    ) -> Any:
        return audio.open(
            format=audio.get_format_from_width(sample_width),
            channels=channels,
            rate=sample_rate,
            output=True,
            output_device_index=device_index,
            frames_per_buffer=self.frames_per_buffer,
        )

    def _open_stream(
        self,
        channels: int,
        sample_width: int,
        sample_rate: int,
        device_index: int | None,
    ) -> None:
        key = (channels, sample_width, sample_rate, device_index)
        if self._stream is not None and self._stream_key == key:
            return
        self.close()
        audio = self._new_audio()
        try:
            try:
                info = audio.get_device_info_by_index(device_index) if device_index is not None else audio.get_default_output_device_info()
            except Exception:
                info = {}
            native_rate = int(float(info.get("defaultSampleRate", 0) or 0))
            max_channels = int(info.get("maxOutputChannels", 0) or 0)
            endpoint_name = str(info.get("name", "")).partition("(")[0].strip().casefold()
            use_cable_stereo = (
                endpoint_name == "cable input" and max_channels == 2 and sample_width == 2
            )
            if use_cable_stereo:
                channel_candidates = (2,)
                rate_candidates = (native_rate, sample_rate)
            else:
                channel_candidates = (
                    channels,
                    2 if max_channels >= 2 else 0,
                    max_channels if 1 < max_channels <= 8 else 0,
                )
                rate_candidates = (sample_rate, native_rate)
            channel_options: list[int] = []
            for value in channel_candidates:
                if value > 0 and value not in channel_options:
                    channel_options.append(value)
            rate_options: list[int] = []
            for value in rate_candidates:
                if value > 0 and value not in rate_options:
                    rate_options.append(value)
            last_error: OSError | None = None
            for attempt_channels in channel_options:
                for attempt_rate in rate_options:
                    try:
                        stream = self._open_stream_object(
                            audio,
                            channels=attempt_channels,
                            sample_width=sample_width,
                            sample_rate=attempt_rate,
                            device_index=device_index,
                        )
                    except OSError as exc:
                        last_error = exc
                        continue
                    self._audio = audio
                    self._stream = stream
                    self._stream_key = key
                    self._output_rate = attempt_rate
                    self._output_channels = attempt_channels
                    return
            raise last_error or RuntimeError("无法打开语音输出设备")
        except Exception:
            audio.terminate()
            raise

    @staticmethod
    def _fit_channels(
        frames: np.ndarray, output_channels: int
    ) -> np.ndarray:
        input_channels = frames.shape[1]
        if output_channels == input_channels:
            return frames
        if output_channels == 1 and input_channels > 1:
            return frames.mean(axis=1, keepdims=True)
        repeats = max(1, output_channels // input_channels)
        expanded = np.tile(frames, (1, repeats))
        if expanded.shape[1] < output_channels:
            expanded = np.repeat(
                expanded, output_channels, axis=1
            )[:, :output_channels]
        return expanded[:, :output_channels]

    def _write_converted(
        self,
        raw: bytes,
        channels: int,
        sample_rate: int,
        output_rate: int,
        output_channels: int,
        stop_event: Any,
    ) -> None:
        frames = np.frombuffer(raw, dtype="<i2")
        frames = frames[: frames.size - frames.size % channels].reshape(-1, channels)
        if frames.shape[0] == 0:
            return
        resampled = self._resample_bandlimited(
            frames.astype(np.float64),
            output_rate,
            sample_rate,
        )
        resampled = self._fit_channels(resampled, output_channels)
        output = np.clip(np.rint(resampled), -32768, 32767).astype("<i2").tobytes()
        chunk_size = self.frames_per_buffer * output_channels * 2
        for offset in range(0, len(output), chunk_size):
            if stop_event is not None and stop_event.is_set():
                return
            self._stream.write(output[offset : offset + chunk_size])

    @staticmethod
    def _resample_bandlimited(
        frames: np.ndarray,
        output_rate: int,
        input_rate: int,
    ) -> np.ndarray:
        """Band-limited FFT resampling avoids metallic linear-interpolation images."""

        input_frames, channels = frames.shape
        target_frames = max(
            1, round(input_frames * output_rate / input_rate)
        )
        if target_frames == input_frames:
            return frames.astype(np.float32)
        pad = 64
        padded = np.pad(
            frames, ((pad, pad), (0, 0)), mode="constant"
        )
        padded_frames = padded.shape[0]
        padded_target = max(
            1, round(padded_frames * output_rate / input_rate)
        )
        spectrum = np.fft.rfft(padded, axis=0)
        target_bins = padded_target // 2 + 1
        resized = np.zeros(
            (target_bins, channels), dtype=np.complex128
        )
        copied = min(spectrum.shape[0], target_bins)
        resized[:copied] = spectrum[:copied]
        output = np.fft.irfft(
            resized, n=padded_target, axis=0
        )
        output *= padded_target / padded_frames
        start = round(pad * output_rate / input_rate)
        result = output[start : start + target_frames]
        if result.shape[0] < target_frames:
            result = np.pad(
                result,
                ((0, target_frames - result.shape[0]), (0, 0)),
                mode="constant",
            )
        return result.astype(np.float32)

    def play_wav(
        self,
        input_path: Path,
        device_index: int | None = None,
        stop_event: Any = None,
    ) -> None:
        """Write PCM frames until EOF or cancellation, releasing nothing until close()."""

        with wave.open(str(input_path), "rb") as wav_file:
            channels = wav_file.getnchannels()
            sample_width = wav_file.getsampwidth()
            sample_rate = wav_file.getframerate()
            if channels < 1 or sample_width < 1 or sample_rate < 1:
                raise ValueError("无效的 WAV 音频")
            self._open_stream(channels, sample_width, sample_rate, device_index)
            output_channels = int(self._output_channels or channels)
            output_rate = int(self._output_rate or sample_rate)
            if (
                output_rate != sample_rate
                or output_channels != channels
            ):
                raw = wav_file.readframes(wav_file.getnframes())
                self._write_converted(
                    raw,
                    channels,
                    sample_rate,
                    output_rate,
                    output_channels,
                    stop_event,
                )
                return
            while stop_event is None or not stop_event.is_set():
                data = wav_file.readframes(self.frames_per_buffer)
                if not data:
                    break
                self._stream.write(data)

    def close(self) -> None:
        stream, audio = self._stream, self._audio
        self._stream = None
        self._audio = None
        self._stream_key = None
        self._output_rate = None
        self._output_channels = None
        if stream is not None:
            try:
                stream.stop_stream()
            except Exception:
                pass
            try:
                stream.close()
            except Exception:
                pass
        if audio is not None:
            try:
                audio.terminate()
            except Exception:
                pass
