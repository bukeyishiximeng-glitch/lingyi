"""Offline Argos Translate integration with D: drive data paths."""

from __future__ import annotations

import importlib
import json
import os
import re
import threading
import uuid
from pathlib import Path
from typing import Any, Protocol


_ARGOS_CACHE: dict[tuple[str, str, str], Any] = {}
_ARGOS_LOCK = threading.RLock()
_SENTENCE_BOUNDARY = re.compile(r"(?<=[。！？!?])|(?<=\.)\s+")
_ARGOS_BEAM_SIZE = 2


def _split_sentences(text: str) -> list[str]:
    cleaned = text.strip()
    if not cleaned:
        return []
    parts = [
        part.strip()
        for part in _SENTENCE_BOUNDARY.split(cleaned)
        if part and part.strip()
    ]
    return parts or [cleaned]


class _FastSentenceSplitter:
    """Avoid loading Stanza for short real-time game utterances."""

    def __init__(self, _pkg: Any = None):
        pass

    def split_sentences(self, text: str) -> list[str]:
        return _split_sentences(text)


def _install_fast_sentencizer(translation: Any) -> None:
    if hasattr(translation, "sentencizer"):
        translation.sentencizer = _FastSentenceSplitter()
        return
    underlying = getattr(translation, "underlying", None)
    if underlying is not None:
        _install_fast_sentencizer(underlying)
        return
    for child_name in ("t1", "t2"):
        child = getattr(translation, child_name, None)
        if child is not None:
            _install_fast_sentencizer(child)


def _find_package_dir(
    model_dir: Path, from_code: str, to_code: str
) -> Path | None:
    packages_dir = model_dir / "argos-packages"
    for metadata_path in sorted(packages_dir.glob("*/metadata.json")):
        try:
            metadata = json.loads(
                metadata_path.read_text(encoding="utf-8")
            )
        except (OSError, ValueError, TypeError):
            continue
        if (
            metadata.get("from_code") == from_code
            and metadata.get("to_code") == to_code
        ):
            return metadata_path.parent
    return None


class _FastArgosTranslation:
    """Translate with the installed Argos CTranslate2 model directly."""

    def __init__(self, package_dir: Path):
        import ctranslate2
        import sentencepiece as spm

        metadata = json.loads(
            (package_dir / "metadata.json").read_text(encoding="utf-8")
        )
        self.target_prefix = str(metadata.get("target_prefix", ""))
        self.translator = ctranslate2.Translator(
            str(package_dir / "model"),
            device="cpu",
            compute_type="auto",
            inter_threads=1,
            intra_threads=0,
        )
        self.processor = spm.SentencePieceProcessor(
            model_file=str(package_dir / "sentencepiece.model")
        )

    def translate(self, text: str) -> str:
        cleaned = text.strip()
        if not cleaned:
            return ""
        sentences = _split_sentences(cleaned)
        tokenized = [
            self.processor.encode(sentence, out_type=str)
            for sentence in sentences
        ]
        target_prefix = (
            [[self.target_prefix]] * len(tokenized)
            if self.target_prefix
            else None
        )
        results = self.translator.translate_batch(
            tokenized,
            target_prefix=target_prefix,
            replace_unknowns=True,
            beam_size=_ARGOS_BEAM_SIZE,
            length_penalty=0.2,
        )
        tokens: list[str] = []
        for result in results:
            tokens.extend(result.hypotheses[0])
        decoded = (
            self.processor.decode_pieces(tokens)
            .replace("▁", " ")
            .replace("_", " ")
            .strip()
        )
        if self.target_prefix and decoded.startswith(self.target_prefix):
            decoded = decoded[len(self.target_prefix) :].lstrip()
        return decoded


def _get_argos_translation(
    model_dir: Path, from_code: str, to_code: str
) -> Any:
    configure_argos_paths(model_dir)
    key = (str(model_dir.resolve()), from_code, to_code)
    with _ARGOS_LOCK:
        cached = _ARGOS_CACHE.get(key)
        if cached is not None:
            return cached
        package_dir = _find_package_dir(model_dir, from_code, to_code)
        if (
            package_dir is not None
            and (package_dir / "sentencepiece.model").is_file()
        ):
            translation = _FastArgosTranslation(package_dir)
        else:
            argos_translate = importlib.import_module(
                "argostranslate.translate"
            )

            translation = argos_translate.get_translation_from_codes(
                from_code, to_code
            )
            _install_fast_sentencizer(translation)
        _ARGOS_CACHE[key] = translation
        return translation


def warm_argos_translations(
    model_dir: Path,
    pairs: tuple[tuple[str, str], ...] = (("en", "zh"), ("zh", "en")),
) -> None:
    """Load and warm both local translation directions ahead of time."""

    for from_code, to_code in pairs:
        _get_argos_translation(model_dir, from_code, to_code).translate(
            "Hello" if from_code == "en" else "你好"
        )


def configure_argos_paths(model_dir: Path) -> None:
    packages_dir = model_dir / "argos-packages"
    os.environ.setdefault("ARGOS_PACKAGES_DIR", str(packages_dir))
    os.environ.setdefault("ARGOS_TRANSLATE_PACKAGE_DIR", str(packages_dir))
    os.environ.setdefault("XDG_DATA_HOME", str(model_dir / "argos-data"))
    os.environ.setdefault("XDG_CONFIG_HOME", str(model_dir / "argos-config"))
    os.environ.setdefault("XDG_CACHE_HOME", str(model_dir / "argos-cache"))
    os.environ.setdefault("ARGOS_BEAM_SIZE", str(_ARGOS_BEAM_SIZE))
    packages_dir.mkdir(parents=True, exist_ok=True)


def prepare_translation_packages(model_dir: Path, pairs: tuple[tuple[str, str], ...]) -> None:
    """Download and install only the explicitly requested language pairs."""

    configure_argos_paths(model_dir)
    argostranslate_package = importlib.import_module(
        "argostranslate.package"
    )

    argostranslate_package.update_package_index()
    available = argostranslate_package.get_available_packages()
    for from_code, to_code in pairs:
        matches = [
            package
            for package in available
            if package.from_code == from_code and package.to_code == to_code
        ]
        if not matches:
            raise RuntimeError(f"找不到 Argos 语言包: {from_code}->{to_code}")
        package = matches[0]
        package_path = package.download()
        argostranslate_package.install_from_path(package_path)


def translate_text(text: str, from_code: str, to_code: str, model_dir: Path) -> str:
    """Translate one text using already installed local packages."""

    cleaned = text.strip()
    if not cleaned:
        return ""
    return _get_argos_translation(
        model_dir, from_code, to_code
    ).translate(cleaned).strip()


class TranslationProvider(Protocol):
    def translate(self, text: str, from_code: str, to_code: str) -> str:
        ...


class TranslationError(RuntimeError):
    """A provider returned an unusable translation response."""


class ArgosProvider:
    def __init__(self, model_dir: Path):
        self.model_dir = model_dir

    def translate(self, text: str, from_code: str, to_code: str) -> str:
        return translate_text(text, from_code, to_code, self.model_dir)


class BaiduProvider:
    token_url = "https://aip.baidubce.com/oauth/2.0/token"
    translate_url = "https://aip.baidubce.com/rpc/2.0/mt/texttrans/v1"

    def __init__(self, api_key: str, secret_key: str, timeout: float = 3.0, session: Any = None):
        if not api_key or not secret_key:
            raise ValueError("百度翻译需要 BAIDU_TRANSLATE_API_KEY 和 BAIDU_TRANSLATE_SECRET_KEY")
        self.api_key = api_key
        self.secret_key = secret_key
        self.timeout = timeout
        self.session = session or self._new_session()
        self._access_token: str | None = None

    @staticmethod
    def _new_session() -> Any:
        import requests

        return requests.Session()

    def _token(self) -> str:
        if self._access_token:
            return self._access_token
        response = self.session.post(
            self.token_url,
            params={
                "grant_type": "client_credentials",
                "client_id": self.api_key,
                "client_secret": self.secret_key,
            },
            timeout=self.timeout,
        )
        response.raise_for_status()
        payload = response.json()
        token = payload.get("access_token")
        if not token:
            raise TranslationError(f"百度鉴权失败: {payload.get('error_description', payload)}")
        self._access_token = str(token)
        return self._access_token

    def translate(self, text: str, from_code: str, to_code: str) -> str:
        cleaned = text.strip()
        if not cleaned:
            return ""
        response = self.session.post(
            self.translate_url,
            params={"access_token": self._token()},
            json={"q": cleaned, "from": from_code, "to": to_code},
            timeout=self.timeout,
        )
        response.raise_for_status()
        payload = response.json()
        if payload.get("error_code"):
            raise TranslationError(f"百度翻译失败: {payload.get('error_msg', payload)}")
        results = payload.get("trans_result") or []
        if not results or not results[0].get("dst"):
            raise TranslationError(f"百度返回缺少译文: {payload}")
        return str(results[0]["dst"]).strip()


class VolcengineProvider:
    url = "https://openspeech.bytedance.com/api/v3/machine_translation/matx_translate"

    def __init__(self, api_key: str, timeout: float = 3.0, session: Any = None):
        if not api_key:
            raise ValueError("火山引擎翻译需要 VOLC_TRANSLATE_API_KEY")
        self.api_key = api_key
        self.timeout = timeout
        self.session = session or BaiduProvider._new_session()

    def translate(self, text: str, from_code: str, to_code: str) -> str:
        cleaned = text.strip()
        if not cleaned:
            return ""
        response = self.session.post(
            self.url,
            headers={
                "X-Api-Key": self.api_key,
                "X-Api-Resource-Id": "volc.speech.mt",
                "X-Api-Request-Id": str(uuid.uuid4()),
                "Content-Type": "application/json",
            },
            json={"source_language": from_code, "target_language": to_code, "text_list": [cleaned]},
            timeout=self.timeout,
        )
        response.raise_for_status()
        payload = response.json()
        if payload.get("code") != 20000000:
            raise TranslationError(f"火山引擎翻译失败: {payload.get('message', payload)}")
        results = (payload.get("data") or {}).get("translation_list") or []
        if not results or not results[0].get("translation"):
            raise TranslationError(f"火山引擎返回缺少译文: {payload}")
        return str(results[0]["translation"]).strip()


class FallbackProvider:
    def __init__(self, primary: TranslationProvider, fallback: TranslationProvider):
        self.primary = primary
        self.fallback = fallback

    def translate(self, text: str, from_code: str, to_code: str) -> str:
        try:
            return self.primary.translate(text, from_code, to_code)
        except Exception as primary_error:
            try:
                return self.fallback.translate(text, from_code, to_code)
            except Exception as fallback_error:
                raise TranslationError(
                    f"在线翻译失败，离线回退也失败: {primary_error}; {fallback_error}"
                ) from fallback_error


def provider_from_environment(name: str, model_dir: Path, fallback_offline: bool) -> TranslationProvider:
    offline = ArgosProvider(model_dir)
    if name == "argos":
        return offline
    if name == "baidu":
        primary: TranslationProvider = BaiduProvider(
            os.getenv("BAIDU_TRANSLATE_API_KEY", ""),
            os.getenv("BAIDU_TRANSLATE_SECRET_KEY", ""),
        )
    elif name == "volc":
        primary = VolcengineProvider(os.getenv("VOLC_TRANSLATE_API_KEY", ""))
    else:
        raise ValueError(f"未知翻译服务商: {name}")
    return FallbackProvider(primary, offline) if fallback_offline else primary
