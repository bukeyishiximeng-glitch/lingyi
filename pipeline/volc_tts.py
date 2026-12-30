"""Volcengine / Doubao TTS v3 unidirectional streaming synthesizer (BYOK)."""

from __future__ import annotations

import base64
import binascii
import json
import os
import sys
import tempfile
import threading
import uuid
import wave
from pathlib import Path
from typing import Any

VOLC_TTS_URL = "https://openspeech.bytedance.com/api/v3/tts/unidirectional"
DEFAULT_VOLC_TTS_RESOURCE_ID = "seed-tts-2.0"
DEFAULT_VOLC_TTS_SPEAKER = "zh_female_vv_uranus_bigtts"
VOLC_TTS_SAMPLE_RATE = 24000

VOLC_TTS_PRESET_SPEAKERS: tuple[tuple[str, str], ...] = (
    ("zh_female_vv_uranus_bigtts", "火山 · 女声 Vivi（默认）"),
    ("zh_male_m191_uranus_bigtts", "火山 · 男声云舟"),
    ("zh_female_xiaohe_uranus_bigtts", "火山 · 女声小何"),
    ("zh_male_taocheng_uranus_bigtts", "火山 · 男声小天"),
)


class VolcengineTtsError(RuntimeError):
    """Raised when Volcengine TTS v3 returns an error or invalid audio."""


def _network_exception_types() -> tuple[type[BaseException], ...]:
    requests_mod = sys.modules.get("requests")
    req_exc = getattr(requests_mod, "RequestException", None)
    if isinstance(req_exc, type) and issubclass(req_exc, BaseException):
        return (req_exc, OSError)
    return (OSError,)


class VolcengineTtsSynthesizer:
    """Online TTS via Volcengine Openspeech v3 unidirectional HTTP stream."""

    def __init__(
        self,
        api_key: str,
        *,
        resource_id: str = DEFAULT_VOLC_TTS_RESOURCE_ID,
        speaker: str = DEFAULT_VOLC_TTS_SPEAKER,
        sample_rate: int = VOLC_TTS_SAMPLE_RATE,
        timeout: float = 8.0,
        session: Any = None,
    ):
        cleaned_key = (api_key or "").strip()
        if not cleaned_key:
            raise ValueError(
                "火山引擎语音合成需要 VOLC_TTS_API_KEY 或 VOLC_TRANSLATE_API_KEY"
            )
        self.api_key = cleaned_key
        self.resource_id = (resource_id or "").strip() or DEFAULT_VOLC_TTS_RESOURCE_ID
        self.speaker = (speaker or "").strip() or DEFAULT_VOLC_TTS_SPEAKER
        self.sample_rate = int(sample_rate) if sample_rate else VOLC_TTS_SAMPLE_RATE
        self.timeout = float(timeout)
        self._owns_session = session is None
        self.session = session if session is not None else self._new_session()
        self._lock = threading.Lock()

    @staticmethod
    def _new_session() -> Any:
        import requests

        return requests.Session()

    def _resolve_speaker(self, voice: str | None) -> str:
        if voice and voice.startswith("volc:"):
            custom = voice.partition(":")[2].strip()
            if custom:
                return custom
        return self.speaker

    def synthesize(
        self,
        text: str,
        language: str,
        output_path: Path,
        voice: str | None = None,
    ) -> Path:
        cleaned = (text or "").strip()
        if not cleaned:
            raise ValueError("语音合成文本不能为空")

        output_path = Path(output_path)
        resolved_speaker = self._resolve_speaker(voice)
        headers = {
            "X-Api-Key": self.api_key,
            "X-Api-Resource-Id": self.resource_id,
            "X-Api-Request-Id": str(uuid.uuid4()),
            "Content-Type": "application/json",
        }
        payload = {
            "user": {"uid": "lingyi"},
            "req_params": {
                "text": cleaned,
                "speaker": resolved_speaker,
                "audio_params": {
                    "format": "pcm",
                    "sample_rate": self.sample_rate,
                },
            },
        }

        pcm_chunks: list[bytes] = []
        completed = False
        net_errors = _network_exception_types()

        with self._lock:
            session = self.session
            if session is None:
                raise VolcengineTtsError("火山引擎语音合成会话已关闭")
            response = None
            try:
                response = session.post(
                    VOLC_TTS_URL,
                    headers=headers,
                    json=payload,
                    timeout=self.timeout,
                    stream=True,
                )
                response.raise_for_status()
                for raw_line in response.iter_lines(decode_unicode=False):
                    if isinstance(raw_line, bytes):
                        line = raw_line.decode("utf-8", errors="replace").strip()
                    else:
                        line = (raw_line or "").strip()
                    if not line:
                        continue
                    try:
                        chunk = json.loads(line)
                    except json.JSONDecodeError as exc:
                        raise VolcengineTtsError(
                            f"火山引擎返回无效响应: {line[:120]}"
                        ) from exc
                    if not isinstance(chunk, dict):
                        raise VolcengineTtsError(
                            f"火山引擎返回格式异常: {type(chunk).__name__}"
                        )

                    code = chunk.get("code")
                    if code is not None and (
                        isinstance(code, bool) or code not in (0, 20000000)
                    ):
                        message = chunk.get("message") or chunk
                        raise VolcengineTtsError(
                            f"火山引擎语音合成失败 (code={code}): {message}"
                        )

                    data = chunk.get("data")
                    if isinstance(data, str) and data:
                        try:
                            pcm_chunks.append(base64.b64decode(data))
                        except (ValueError, binascii.Error) as exc:
                            raise VolcengineTtsError(
                                "火山引擎返回音频解码失败"
                            ) from exc

                    if code == 20000000:
                        completed = True
                        break
            except net_errors as exc:
                raise VolcengineTtsError(str(exc)) from exc
            finally:
                if response is not None:
                    close_response = getattr(response, "close", None)
                    if callable(close_response):
                        try:
                            close_response()
                        except Exception:
                            pass

        if not completed:
            raise VolcengineTtsError("火山引擎流未正常结束")

        pcm_bytes = b"".join(pcm_chunks)
        if not pcm_bytes:
            raise VolcengineTtsError("火山引擎返回空音频")
        if len(pcm_bytes) < 2 or len(pcm_bytes) % 2 != 0:
            raise VolcengineTtsError("火山引擎返回无效 PCM 音频")

        output_path.parent.mkdir(parents=True, exist_ok=True)
        tmp_file = tempfile.NamedTemporaryFile(
            dir=output_path.parent,
            suffix=".wav.tmp",
            delete=False,
        )
        tmp_path = Path(tmp_file.name)
        tmp_file.close()
        try:
            with wave.open(str(tmp_path), "wb") as wav_file:
                wav_file.setnchannels(1)
                wav_file.setsampwidth(2)
                wav_file.setframerate(self.sample_rate)
                wav_file.writeframes(pcm_bytes)
            os.replace(tmp_path, output_path)
        except Exception:
            try:
                tmp_path.unlink(missing_ok=True)
            except OSError:
                pass
            raise
        return output_path

    def close(self) -> None:
        with self._lock:
            if not self._owns_session or self.session is None:
                return
            session = self.session
            self.session = None
            close_session = getattr(session, "close", None)
            if callable(close_session):
                try:
                    close_session()
                except Exception:
                    pass
