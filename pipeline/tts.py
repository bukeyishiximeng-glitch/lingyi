"""Ordered local text-to-speech playback for translated subtitles."""

from __future__ import annotations

import base64
import queue
import shutil
import subprocess
import sys
import threading
import uuid
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable

PROJECT_ROOT = Path(__file__).resolve().parents[1]
DEFAULT_SCRIPT = PROJECT_ROOT / "scripts" / "sapi_tts_worker.ps1"
DEFAULT_TEMP_DIR = PROJECT_ROOT / "temp" / "tts"


@dataclass(frozen=True)
class SpeechJob:
    text: str
    language: str
    voice: str | None = None


class WindowsSapiSynthesizer:
    """Offline Windows SAPI synthesis through one persistent PowerShell worker."""

    def __init__(
        self,
        script_path: Path | None = None,
        process_factory: Callable[..., Any] = subprocess.Popen,
    ):
        self.script_path = Path(script_path or DEFAULT_SCRIPT)
        self._process_factory = process_factory
        self._process: Any = None
        self._lock = threading.Lock()

    @staticmethod
    def _encode(value: str) -> str:
        return base64.b64encode(value.encode("utf-8")).decode("ascii")

    @staticmethod
    def _decode_error(payload: str) -> str:
        if not payload:
            return "本地语音合成失败"
        try:
            return base64.b64decode(payload).decode("utf-8", errors="replace")
        except Exception:
            return payload

    def _powershell(self) -> str:
        for name in ("powershell.exe", "pwsh.exe"):
            path = shutil.which(name)
            if path:
                return path
        raise RuntimeError("未找到 PowerShell，无法使用 Windows 本地语音")

    def _ensure_process(self) -> Any:
        with self._lock:
            if self._process is not None and self._process.poll() is None:
                return self._process
            if not self.script_path.is_file():
                raise RuntimeError(f"未找到语音合成脚本: {self.script_path}")
            flags = int(getattr(subprocess, "CREATE_NO_WINDOW", 0)) if sys.platform == "win32" else 0
            command = [
                self._powershell(),
                "-NoLogo",
                "-NoProfile",
                "-NonInteractive",
                "-ExecutionPolicy",
                "Bypass",
                "-File",
                str(self.script_path),
            ]
            process = self._process_factory(
                command,
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL,
                text=True,
                encoding="utf-8",
                errors="replace",
                bufsize=1,
                creationflags=flags,
            )
            if process.stdin is None or process.stdout is None:
                raise RuntimeError("无法启动 Windows 本地语音进程")
            self._process = process
            return process

    def synthesize(
        self,
        text: str,
        language: str,
        output_path: Path,
        voice: str | None = None,
    ) -> Path:
        output_path = Path(output_path)
        output_path.parent.mkdir(parents=True, exist_ok=True)
        process = self._ensure_process()
        request = (
            f"{self._encode(text)}|{language or ''}|"
            f"{self._encode(str(output_path.resolve()))}"
        )
        if voice and voice.startswith("sapi:"):
            request += f"|{self._encode(voice[5:])}"
        request += "\n"
        try:
            process.stdin.write(request)
            process.stdin.flush()
            response = process.stdout.readline().strip()
        except (OSError, ValueError) as exc:
            self.close()
            raise RuntimeError(f"无法连接 Windows 本地语音: {exc}") from exc
        if response == "OK":
            if output_path.is_file() and output_path.stat().st_size > 44:
                return output_path
            raise RuntimeError("本地语音合成未生成有效音频")
        if response.startswith("ERR|"):
            raise RuntimeError(self._decode_error(response[4:]))
        self.close()
        raise RuntimeError("Windows 本地语音进程意外退出")

    def close(self) -> None:
        with self._lock:
            process = self._process
            self._process = None
        if process is None:
            return
        try:
            if process.poll() is None:
                process.terminate()
                try:
                    process.wait(timeout=0.5)
                except subprocess.TimeoutExpired:
                    process.kill()
        except Exception:
            pass


class SpeechService:
    """Synthesize and play queued translations sequentially with a bounded backlog."""

    def __init__(
        self,
        *,
        output_device_index: int | None = None,
        maxsize: int = 2,
        synthesizer: Any = None,
        player: Any = None,
        temp_dir: Path | None = None,
        on_error: Callable[[str], None] | None = None,
        close_synthesizer: bool = True,
    ):
        self.output_device_index = output_device_index
        self.maxsize = max(1, maxsize)
        if synthesizer is None:
            from pipeline.voices import LocalVoiceSynthesizer

            synthesizer = LocalVoiceSynthesizer()
        self._synthesizer = synthesizer
        if player is None:
            from audio.playback import AudioOutputPlayer

            player = AudioOutputPlayer()
        self._player = player
        self._temp_dir = Path(temp_dir or DEFAULT_TEMP_DIR)
        self._temp_dir.mkdir(parents=True, exist_ok=True)
        self._on_error = on_error
        self._close_synthesizer = close_synthesizer
        self._queue: queue.Queue[SpeechJob] = queue.Queue(maxsize=self.maxsize)
        self._stop = threading.Event()
        self._busy = threading.Event()
        self._dropped = 0
        self._worker = threading.Thread(
            target=self._run, name="translation-tts", daemon=True
        )
        self._worker.start()

    @property
    def is_busy(self) -> bool:
        return self._busy.is_set()

    @property
    def dropped(self) -> int:
        return self._dropped

    def set_output_device(self, device_index: int | None) -> None:
        self.output_device_index = device_index

    def speak(self, text: str, language: str, voice: str | None = None) -> bool:
        cleaned = (text or "").strip()
        if not cleaned or self._stop.is_set():
            return False
        job = SpeechJob(cleaned, language or "", voice)
        if self._queue.full():
            try:
                self._queue.get_nowait()
                self._dropped += 1
            except queue.Empty:
                pass
        try:
            self._queue.put_nowait(job)
            return True
        except queue.Full:
            self._dropped += 1
            return False

    def clear_pending(self) -> None:
        while True:
            try:
                self._queue.get_nowait()
            except queue.Empty:
                return

    def _run(self) -> None:
        while not self._stop.is_set():
            try:
                job = self._queue.get(timeout=0.1)
            except queue.Empty:
                continue
            self._busy.set()
            wav_path = self._temp_dir / f"tts-{uuid.uuid4().hex}.wav"
            try:
                if self._stop.is_set():
                    break
                result = self._synthesizer.synthesize(
                    job.text, job.language, wav_path, job.voice
                )
                audio_path = Path(result) if result is not None else wav_path
                if self._stop.is_set():
                    continue
                self._player.play_wav(
                    audio_path,
                    device_index=self.output_device_index,
                    stop_event=self._stop,
                )
            except Exception as exc:
                if not self._stop.is_set() and self._on_error is not None:
                    try:
                        self._on_error(str(exc))
                    except Exception:
                        pass
            finally:
                self._busy.clear()
                try:
                    wav_path.unlink(missing_ok=True)
                except OSError:
                    pass

    def close(self) -> None:
        if self._stop.is_set():
            return
        self._stop.set()
        self.clear_pending()
        if self._close_synthesizer:
            close_synth = getattr(self._synthesizer, "close", None)
            if callable(close_synth):
                try:
                    close_synth()
                except Exception:
                    pass
        self._worker.join(timeout=1.2)
        close_player = getattr(self._player, "close", None)
        if callable(close_player):
            try:
                close_player()
            except Exception:
                pass
        try:
            self._temp_dir.rmdir()
        except OSError:
            pass
