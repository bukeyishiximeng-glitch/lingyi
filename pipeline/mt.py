"""Offline Argos Translate integration with D: drive data paths."""

from __future__ import annotations

import importlib
import json
import os
import re
import shutil
import threading
import tempfile
import urllib.request
import uuid
import zipfile
from collections import OrderedDict
from pathlib import Path
from typing import Any, Protocol


SUPPORTED_LANGUAGES: dict[str, str] = {
    "中文": "zh",
    "英语": "en",
    "日语": "ja",
    "韩语": "ko",
    "俄语": "ru",
}
LANGUAGE_NAMES: dict[str, str] = {
    code: name for name, code in SUPPORTED_LANGUAGES.items()
}

_BAIDU_LANG_MAP: dict[str, str] = {
    "zh": "zh",
    "en": "en",
    "ja": "jp",
    "ko": "kor",
    "ru": "ru",
    "auto": "auto",
}

_VOLC_LANG_MAP: dict[str, str] = {
    "zh": "zh",
    "zh-cn": "zh",
    "zh-hans": "zh",
    "en": "en",
    "en-us": "en",
    "ja": "ja",
    "jp": "ja",
    "ko": "ko",
    "kor": "ko",
    "ru": "ru",
    "auto": "auto",
}


def _baidu_lang_code(code: str) -> str:
    normalized = code.strip().lower()
    return _BAIDU_LANG_MAP.get(normalized, code)


def _volc_lang_code(code: str) -> str:
    normalized = code.strip().lower().replace("_", "-")
    if normalized in _VOLC_LANG_MAP:
        return _VOLC_LANG_MAP[normalized]
    base = normalized.split("-", 1)[0]
    return _VOLC_LANG_MAP.get(base, code)


_ARGOS_CACHE: dict[tuple[str, str, str], Any] = {}
_ARGOS_LOCK = threading.RLock()
_SENTENCE_BOUNDARY = re.compile(r"(?<=[。！？!?])|(?<=\.)\s+")
_ARGOS_BEAM_SIZE = 2

_TRANSLATION_CACHE_MAXSIZE = 256
_TRANSLATION_CACHE_MAX_CHARS = 80
_TRANSLATION_CACHE: OrderedDict[tuple[str, str, str, str], str] = OrderedDict()
_TRANSLATION_CACHE_LOCK = threading.Lock()

_CJK_CHAR_RE = re.compile(r"[\u3400-\u4dbf\u4e00-\u9fff]")
_ZH_SPACE_BETWEEN_CJK_RE = re.compile(
    r"(?<=[\u3400-\u4dbf\u4e00-\u9fff])\s+(?=[\u3400-\u4dbf\u4e00-\u9fff])"
)
_ZH_PUNCT_SPACE_RE = re.compile(
    r"\s*([，。！？；：、（）【】《》「」『』“”‘’—…·])\s*"
)
_ZH_DUP_PUNCT_RE = re.compile(r"([，。！？；：、])\1+")
_ZH_ELLIPSIS_OVERFLOW_RE = re.compile(r"…{3,}")
_ZH_DASH_OVERFLOW_RE = re.compile(r"—{3,}")

_KANA_CHAR_RE = re.compile(r"[\u3040-\u309f\u30a0-\u30ff\u31f0-\u31ff]")
_JA_CHAR_CLASS = (
    r"\u3005-\u3007\u3040-\u309f\u30a0-\u30ff\u31f0-\u31ff"
    r"\u3400-\u4dbf\u4e00-\u9fff\uf900-\ufaff"
)
_JA_SPACE_BETWEEN_CHARS_RE = re.compile(
    rf"(?<=[{_JA_CHAR_CLASS}])\s+(?=[{_JA_CHAR_CLASS}])"
)
_JA_PUNCT_SPACE_RE = re.compile(
    r"\s*([、。，！？；：「」『』（）【】《》“”‘’—…・])\s*"
)
_JA_DUP_PUNCT_RE = re.compile(r"([、。，！？；：])\1+")

_EN_SPACE_BEFORE_PUNCT_RE = re.compile(r"\s+([,.!?;:])")
_EN_ELLIPSIS_OVERFLOW_RE = re.compile(r"\.{3,}")
_EN_DOUBLE_DOT_RE = re.compile(r"(?<!\.)\.\.(?!\.)")
_EN_DUP_PUNCT_RE = re.compile(r"([,!?;:])\1+")


def _clean_translation(text: str, to_code: str = "") -> str:
    """Clean SentencePiece markers, redundant spaces, and duplicate punctuation."""

    if not text:
        return ""
    cleaned = re.sub(r"\s+", " ", text.replace("▁", " ")).strip()
    if not cleaned:
        return ""
    target = to_code.lower()
    if target.startswith(("en", "ko", "ru")):
        cleaned = _EN_SPACE_BEFORE_PUNCT_RE.sub(r"\1", cleaned)
        cleaned = _EN_ELLIPSIS_OVERFLOW_RE.sub("...", cleaned)
        cleaned = _EN_DOUBLE_DOT_RE.sub(".", cleaned)
        cleaned = _EN_DUP_PUNCT_RE.sub(r"\1", cleaned)
        return cleaned.strip()
    if target.startswith(("ja", "jp")) or (
        not target and _KANA_CHAR_RE.search(cleaned)
    ):
        cleaned = _JA_PUNCT_SPACE_RE.sub(r"\1", cleaned)
        cleaned = _EN_SPACE_BEFORE_PUNCT_RE.sub(r"\1", cleaned)
        cleaned = _JA_SPACE_BETWEEN_CHARS_RE.sub("", cleaned)
        cleaned = _ZH_ELLIPSIS_OVERFLOW_RE.sub("……", cleaned)
        cleaned = _ZH_DASH_OVERFLOW_RE.sub("——", cleaned)
        cleaned = _JA_DUP_PUNCT_RE.sub(r"\1", cleaned)
        return cleaned.strip()
    if target.startswith("zh") or _CJK_CHAR_RE.search(cleaned):
        cleaned = _ZH_PUNCT_SPACE_RE.sub(r"\1", cleaned)
        cleaned = _ZH_SPACE_BETWEEN_CJK_RE.sub("", cleaned)
        cleaned = _ZH_ELLIPSIS_OVERFLOW_RE.sub("……", cleaned)
        cleaned = _ZH_DASH_OVERFLOW_RE.sub("——", cleaned)
        cleaned = _ZH_DUP_PUNCT_RE.sub(r"\1", cleaned)
        return cleaned.strip()
    return cleaned


def clear_translation_cache() -> None:
    """Clear the short-utterance LRU cache for translate_text."""

    with _TRANSLATION_CACHE_LOCK:
        _TRANSLATION_CACHE.clear()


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


def _is_valid_argos_package(package_dir: Path) -> bool:
    required = (
        package_dir / "metadata.json",
        package_dir / "model" / "model.bin",
        package_dir / "sentencepiece.model",
    )
    for path in required:
        try:
            if not path.is_file() or path.stat().st_size <= 0:
                return False
        except OSError:
            return False
    return True


def _find_package_dir(
    model_dir: Path, from_code: str, to_code: str
) -> Path | None:
    packages_dir = model_dir / "argos-packages"
    for metadata_path in sorted(packages_dir.glob("*/metadata.json")):
        if not _is_valid_argos_package(metadata_path.parent):
            continue
        try:
            metadata = json.loads(
                metadata_path.read_text(encoding="utf-8")
            )
        except (OSError, ValueError, TypeError):
            continue
        if not isinstance(metadata, dict):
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
        self.to_code = str(metadata.get("to_code", ""))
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
        decoded = self.processor.decode_pieces(tokens).replace("▁", " ").strip()
        if self.target_prefix and decoded.startswith(self.target_prefix):
            decoded = decoded[len(self.target_prefix) :].lstrip()
        return _clean_translation(decoded, self.to_code)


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
            if translation is None:
                raise TranslationError(
                    f"未安装 Argos 离线语言包: {from_code}->{to_code}"
                )
            _install_fast_sentencizer(translation)
        _ARGOS_CACHE[key] = translation
        return translation


_WARMUP_SAMPLES: dict[str, str] = {
    "en": "Hello",
    "zh": "你好",
    "ja": "こんにちは",
    "ko": "안녕하세요",
    "ru": "Привет",
}
ARGOS_PACKAGE_INDEX_URL = (
    "https://raw.githubusercontent.com/argosopentech/argospm-index/main/index.json"
)


def warm_argos_translations(
    model_dir: Path,
    pairs: tuple[tuple[str, str], ...] = (("en", "zh"), ("zh", "en")),
) -> None:
    """Load and warm installed local translation directions without polluting LRU cache."""

    expanded: list[tuple[str, str]] = []
    for from_code, to_code in pairs:
        src = from_code.strip().lower()
        tgt = to_code.strip().lower()
        if not src or not tgt or src == tgt:
            continue
        if _find_package_dir(model_dir, src, tgt) is not None:
            if (src, tgt) not in expanded:
                expanded.append((src, tgt))
            continue
        for pair in required_argos_pairs(src, tgt):
            if pair not in expanded:
                expanded.append(pair)
    for from_code, to_code in expanded:
        if _find_package_dir(model_dir, from_code, to_code) is None:
            continue
        sample = _WARMUP_SAMPLES.get(from_code.strip().lower(), "Hello")
        _get_argos_translation(model_dir, from_code, to_code).translate(sample)


def configure_argos_paths(model_dir: Path) -> None:
    packages_dir = model_dir / "argos-packages"
    os.environ.setdefault("ARGOS_PACKAGES_DIR", str(packages_dir))
    os.environ.setdefault("ARGOS_TRANSLATE_PACKAGE_DIR", str(packages_dir))
    os.environ.setdefault("XDG_DATA_HOME", str(model_dir / "argos-data"))
    os.environ.setdefault("XDG_CONFIG_HOME", str(model_dir / "argos-config"))
    os.environ.setdefault("XDG_CACHE_HOME", str(model_dir / "argos-cache"))
    os.environ.setdefault("ARGOS_BEAM_SIZE", str(_ARGOS_BEAM_SIZE))
    packages_dir.mkdir(parents=True, exist_ok=True)


def required_argos_pairs(
    from_code: str, to_code: str
) -> tuple[tuple[str, str], ...]:
    """Return direct or English-pivoted Argos package pairs needed for translation."""

    src = from_code.strip().lower()
    tgt = to_code.strip().lower()
    if not src or not tgt or src == tgt:
        return ()
    if src == "en" or tgt == "en":
        return ((src, tgt),)
    return ((src, "en"), ("en", tgt))


def missing_argos_pairs(
    model_dir: Path, pairs: tuple[tuple[str, str], ...]
) -> tuple[tuple[str, str], ...]:
    """Return expanded Argos pairs that are not yet installed locally."""

    expanded: list[tuple[str, str]] = []
    for from_code, to_code in pairs:
        src = from_code.strip().lower()
        tgt = to_code.strip().lower()
        if not src or not tgt or src == tgt:
            continue
        # If a direct package is already installed, no pivot download is needed.
        if _find_package_dir(model_dir, src, tgt) is not None:
            continue
        for pair in required_argos_pairs(src, tgt):
            if pair not in expanded:
                expanded.append(pair)
    return tuple(
        (from_code, to_code)
        for from_code, to_code in expanded
        if _find_package_dir(model_dir, from_code, to_code) is None
    )


def _safe_extract_argos_model(archive_path: Path, packages_dir: Path) -> Path:
    """Extract an .argosmodel zip archive safely into packages_dir."""

    with zipfile.ZipFile(archive_path) as package:
        entries = package.infolist()
        if not entries:
            raise RuntimeError("Argos 语言包压缩包为空")
        top_levels: set[str] = set()
        for entry in entries:
            name = entry.filename.replace("\\", "/").lstrip("/")
            if not name:
                continue
            parts = [p for p in name.split("/") if p]
            if any(p in {".", ".."} or ":" in p for p in parts):
                raise RuntimeError("Argos 语言包包含无效路径")
            top_levels.add(parts[0])
        base = packages_dir.resolve()
        for entry in entries:
            name = entry.filename.replace("\\", "/").lstrip("/")
            if not name:
                continue
            dest = (packages_dir / name).resolve()
            if not str(dest).startswith(str(base) + os.sep) and dest != base:
                raise RuntimeError("Argos 语言包包含越界路径")
            if entry.is_dir():
                dest.mkdir(parents=True, exist_ok=True)
            else:
                dest.parent.mkdir(parents=True, exist_ok=True)
                with package.open(entry) as src, dest.open("wb") as out:
                    out.write(src.read())
        root_name = sorted(top_levels)[0]
        return packages_dir / root_name


def download_argos_package_stdlib(
    model_dir: Path,
    from_code: str,
    to_code: str,
    index_url: str = ARGOS_PACKAGE_INDEX_URL,
    timeout: float = 30.0,
) -> Path:
    """Download and extract one Argos package using only Python stdlib."""

    configure_argos_paths(model_dir)
    existing = _find_package_dir(model_dir, from_code, to_code)
    if existing is not None:
        return existing
    request = urllib.request.Request(index_url, headers={"User-Agent": "LingYi"})
    with urllib.request.urlopen(request, timeout=timeout) as response:
        index_data = json.loads(response.read().decode("utf-8"))
    if not isinstance(index_data, list):
        raise RuntimeError("Argos 语言包索引格式无效")
    download_url = ""
    for item in index_data:
        if (
            isinstance(item, dict)
            and item.get("from_code") == from_code
            and item.get("to_code") == to_code
        ):
            links = item.get("links") or []
            if links and isinstance(links[0], str) and links[0].startswith(("https://", "http://")):
                download_url = links[0]
                break
    if not download_url:
        raise RuntimeError(f"找不到 Argos 语言包: {from_code}->{to_code}")
    cache_dir = model_dir / "argos-cache"
    cache_dir.mkdir(parents=True, exist_ok=True)
    packages_dir = model_dir / "argos-packages"
    packages_dir.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(
        prefix=f"argos-{from_code}-{to_code}-",
        suffix=".argosmodel",
        dir=cache_dir,
        delete=False,
    ) as tmp:
        tmp_path = Path(tmp.name)
    staging_dir: Path | None = None
    try:
        staging_dir = Path(
            tempfile.mkdtemp(prefix=f"argos-extract-{from_code}-{to_code}-", dir=cache_dir)
        )
        dl_req = urllib.request.Request(download_url, headers={"User-Agent": "LingYi"})
        with urllib.request.urlopen(dl_req, timeout=timeout) as src, tmp_path.open("wb") as out:
            while chunk := src.read(256 * 1024):
                out.write(chunk)
        extracted = _safe_extract_argos_model(tmp_path, staging_dir)
        if not _is_valid_argos_package(extracted):
            raise RuntimeError(f"Argos 语言包缺少必要模型文件: {from_code}->{to_code}")
        try:
            metadata = json.loads((extracted / "metadata.json").read_text(encoding="utf-8"))
        except (OSError, ValueError, TypeError) as exc:
            raise RuntimeError(f"Argos 语言包元数据无效: {from_code}->{to_code}") from exc
        if not isinstance(metadata, dict):
            raise RuntimeError(f"Argos 语言包元数据无效: {from_code}->{to_code}")
        if metadata.get("from_code") != from_code or metadata.get("to_code") != to_code:
            raise RuntimeError(f"Argos 语言包语言对不匹配: {from_code}->{to_code}")
        target_dir = packages_dir / extracted.name
        if target_dir.exists():
            shutil.rmtree(target_dir)
        try:
            shutil.move(str(extracted), str(target_dir))
        except Exception:
            if target_dir.exists() and not _is_valid_argos_package(target_dir):
                shutil.rmtree(target_dir, ignore_errors=True)
            raise
        installed = target_dir
    finally:
        tmp_path.unlink(missing_ok=True)
        if staging_dir is not None:
            shutil.rmtree(staging_dir, ignore_errors=True)
    if _find_package_dir(model_dir, from_code, to_code) is None:
        raise RuntimeError(f"Argos 语言包安装后校验失败: {from_code}->{to_code}")
    with _ARGOS_LOCK:
        _ARGOS_CACHE.clear()
    clear_translation_cache()
    return installed


def ensure_argos_packages(
    model_dir: Path,
    pairs: tuple[tuple[str, str], ...],
    index_url: str = ARGOS_PACKAGE_INDEX_URL,
) -> tuple[tuple[str, str], ...]:
    """Ensure all requested language pairs are installed via stdlib downloader."""

    missing = missing_argos_pairs(model_dir, pairs)
    for from_code, to_code in missing:
        download_argos_package_stdlib(model_dir, from_code, to_code, index_url=index_url)
    return missing


def prepare_translation_packages(model_dir: Path, pairs: tuple[tuple[str, str], ...]) -> None:
    """Download and install only the explicitly requested language pairs."""

    configure_argos_paths(model_dir)
    missing = missing_argos_pairs(model_dir, pairs)
    if not missing:
        return

    try:
        argostranslate_package = importlib.import_module("argostranslate.package")
    except ModuleNotFoundError:
        for from_code, to_code in missing:
            download_argos_package_stdlib(model_dir, from_code, to_code)
        return

    argostranslate_package.update_package_index()
    available = argostranslate_package.get_available_packages()
    for from_code, to_code in missing:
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
    with _ARGOS_LOCK:
        _ARGOS_CACHE.clear()
    clear_translation_cache()


def _translate_argos_uncached(
    cleaned: str, from_code: str, to_code: str, model_dir: Path
) -> str:
    direct_pkg = _find_package_dir(model_dir, from_code, to_code)
    if direct_pkg is not None:
        return (
            _get_argos_translation(model_dir, from_code, to_code)
            .translate(cleaned)
            .strip()
        )
    if from_code != "en" and to_code != "en":
        src_en_pkg = _find_package_dir(model_dir, from_code, "en")
        en_tgt_pkg = _find_package_dir(model_dir, "en", to_code)
        if src_en_pkg is not None and en_tgt_pkg is not None:
            pivot_text = (
                _get_argos_translation(model_dir, from_code, "en")
                .translate(cleaned)
                .strip()
            )
            if not pivot_text:
                return ""
            raw = _get_argos_translation(model_dir, "en", to_code).translate(
                pivot_text
            )
            return _clean_translation(raw, to_code)
        try:
            direct = _get_argos_translation(model_dir, from_code, to_code)
        except Exception:
            direct = None
        if direct is not None:
            return direct.translate(cleaned).strip()
        pivot_text = (
            _get_argos_translation(model_dir, from_code, "en")
            .translate(cleaned)
            .strip()
        )
        if not pivot_text:
            return ""
        raw = _get_argos_translation(model_dir, "en", to_code).translate(
            pivot_text
        )
        return _clean_translation(raw, to_code)
    return (
        _get_argos_translation(model_dir, from_code, to_code)
        .translate(cleaned)
        .strip()
    )


def translate_text(text: str, from_code: str, to_code: str, model_dir: Path) -> str:
    """Translate one text using already installed local packages."""

    cleaned = text.strip()
    if not cleaned:
        return ""
    src = from_code.strip().lower()
    tgt = to_code.strip().lower()
    if src and tgt and src == tgt and src != "auto":
        return cleaned
    cacheable = len(cleaned) <= _TRANSLATION_CACHE_MAX_CHARS
    cache_key = (os.path.abspath(model_dir), from_code, to_code, cleaned)
    if cacheable:
        with _TRANSLATION_CACHE_LOCK:
            cached = _TRANSLATION_CACHE.get(cache_key)
            if cached is not None:
                _TRANSLATION_CACHE.move_to_end(cache_key)
                return cached
    translated = _translate_argos_uncached(
        cleaned, from_code, to_code, model_dir
    )
    if cacheable and translated:
        with _TRANSLATION_CACHE_LOCK:
            _TRANSLATION_CACHE[cache_key] = translated
            _TRANSLATION_CACHE.move_to_end(cache_key)
            while len(_TRANSLATION_CACHE) > _TRANSLATION_CACHE_MAXSIZE:
                _TRANSLATION_CACHE.popitem(last=False)
    return translated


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
        src = from_code.strip().lower()
        tgt = to_code.strip().lower()
        if src and tgt and src == tgt and src != "auto":
            return cleaned
        response = self.session.post(
            self.translate_url,
            params={"access_token": self._token()},
            json={
                "q": cleaned,
                "from": _baidu_lang_code(from_code),
                "to": _baidu_lang_code(to_code),
            },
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
        src = _volc_lang_code(from_code)
        tgt = _volc_lang_code(to_code)
        if (
            src
            and tgt
            and src.strip().lower() == tgt.strip().lower()
            and src.strip().lower() != "auto"
        ):
            return cleaned
        response = self.session.post(
            self.url,
            headers={
                "X-Api-Key": self.api_key,
                "X-Api-Resource-Id": "volc.speech.mt",
                "X-Api-Request-Id": str(uuid.uuid4()),
                "Content-Type": "application/json",
            },
            json={"source_language": src, "target_language": tgt, "text_list": [cleaned]},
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
