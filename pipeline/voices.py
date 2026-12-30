"""Local Kokoro neural voices (Apache-2.0) with downloadable voice packs."""

from __future__ import annotations

import json
import logging
import os
import re
import shutil
import sys
import tarfile
import tempfile
import threading
import time
import urllib.request
import uuid
import wave
import zipfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable

import numpy as np

from pipeline.tts import WindowsSapiSynthesizer

PROJECT_ROOT = Path(__file__).resolve().parents[1]
MODEL_ROOT = PROJECT_ROOT / "models"
DEFAULT_PACK_ID = "kokoro_v1_1"
DEFAULT_VOICE_DIR = MODEL_ROOT / "kokoro-v1_1"
VOICE_LIBRARY_DIR = MODEL_ROOT / "voices"
MELO_MODEL_DIR = MODEL_ROOT / "melo-tts-zh_en"
MELO_VOICE = "melo:zh_en"
KOKORO_GAME_LEXICON = Path(__file__).with_name("kokoro-game-lexicon.txt")
MELO_REQUIRED_FILES = (
    "model.onnx",
    "lexicon.txt",
    "tokens.txt",
)

KOKORO_FILE_SIZES = {
    "model.onnx": 325_561_476,
    "voices.bin": 53_790_720,
    "tokens.txt": 1_111,
    "lexicon-us-en.txt": 5_956_885,
    "lexicon-gb-en.txt": 6_366_635,
    "lexicon-zh.txt": 2_120_131,
}
KOKORO_V1_0_FILE_SIZES = {
    "model.onnx": 325_560_556,
    "voices.bin": 28_200_960,
    "tokens.txt": 687,
    "lexicon-us-en.txt": 5_956_885,
    "lexicon-gb-en.txt": 6_366_635,
    "lexicon-zh.txt": 2_365_182,
}
KOKORO_LICENSE_SIZE = 11_358
KOKORO_BASE_URL = (
    "https://huggingface.co/csukuangfj/kokoro-multi-lang-v1_1/resolve/main/"
)
KOKORO_V1_0_BASE_URL = (
    "https://huggingface.co/csukuangfj/kokoro-multi-lang-v1_0/resolve/main/"
)
SAPI_VOICE = "sapi"
SAPI_LABEL = "系统语音（旧版）"
AUTO_VOICE = "auto"
AUTO_VOICE_LABEL = "自动双语（推荐）"


@dataclass(frozen=True)
class VoiceSpec:
    id: str
    language: str
    label: str
    speaker_id: int
    speaker_name: str


@dataclass(frozen=True)
class VoicePack:
    id: str
    title: str
    description: str
    license: str
    source_url: str
    directory: Path
    base_url: str
    file_sizes: dict[str, int] = field(default_factory=dict)
    voice_ids: tuple[str, ...] = ()
    engine: str = "kokoro"
    archive_url: str = ""


DEFAULT_VOICES: dict[str, str] = {
    "zh": "kokoro:zf_001",
    "en": "kokoro:af_sol",
}

_BASE_VOICE_SPECS: dict[str, VoiceSpec] = {
    "kokoro:zf_001": VoiceSpec("kokoro:zf_001", "zh", "中文 · 女声 1", 3, "zf_001"),
    "kokoro:zf_017": VoiceSpec("kokoro:zf_017", "zh", "中文 · 女声 2", 11, "zf_017"),
    "kokoro:zf_032": VoiceSpec("kokoro:zf_032", "zh", "中文 · 女声 3", 21, "zf_032"),
    "kokoro:zf_074": VoiceSpec("kokoro:zf_074", "zh", "中文 · 女声 4", 41, "zf_074"),
    "kokoro:zm_009": VoiceSpec("kokoro:zm_009", "zh", "中文 · 男声 1", 58, "zm_009"),
    "kokoro:zm_025": VoiceSpec("kokoro:zm_025", "zh", "中文 · 男声 2", 67, "zm_025"),
    "kokoro:zm_080": VoiceSpec("kokoro:zm_080", "zh", "中文 · 男声 3", 93, "zm_080"),
    "kokoro:af_sol": VoiceSpec("kokoro:af_sol", "en", "英文 · Sol", 1, "af_sol"),
    "kokoro:af_maple": VoiceSpec("kokoro:af_maple", "en", "英文 · Maple", 0, "af_maple"),
    "kokoro:bf_vale": VoiceSpec("kokoro:bf_vale", "en", "英文 · Vale", 2, "bf_vale"),
    "kokoro_v1_0:zf_xiaobei": VoiceSpec("kokoro_v1_0:zf_xiaobei", "zh", "扩展 · 中文女声 1", 33, "zf_xiaobei"),
    "kokoro_v1_0:zf_xiaoxiao": VoiceSpec("kokoro_v1_0:zf_xiaoxiao", "zh", "扩展 · 中文女声 2", 35, "zf_xiaoxiao"),
    "kokoro_v1_0:zm_yunjian": VoiceSpec("kokoro_v1_0:zm_yunjian", "zh", "扩展 · 中文男声 1", 37, "zm_yunjian"),
    "kokoro_v1_0:zm_yunyang": VoiceSpec("kokoro_v1_0:zm_yunyang", "zh", "扩展 · 中文男声 2", 40, "zm_yunyang"),
    "kokoro_v1_0:af_heart": VoiceSpec("kokoro_v1_0:af_heart", "en", "扩展 · 英文 Heart", 0, "af_heart"),
    "kokoro_v1_0:af_bella": VoiceSpec("kokoro_v1_0:af_bella", "en", "扩展 · 英文 Bella", 3, "af_bella"),
    "kokoro_v1_0:am_adam": VoiceSpec("kokoro_v1_0:am_adam", "en", "扩展 · 英文 Adam", 11, "am_adam"),
    "kokoro_v1_0:am_michael": VoiceSpec("kokoro_v1_0:am_michael", "en", "扩展 · 英文 Michael", 16, "am_michael"),
    "kokoro_v1_0:bf_emma": VoiceSpec("kokoro_v1_0:bf_emma", "en", "扩展 · 英文 Emma", 21, "bf_emma"),
    "kokoro_v1_0:bm_george": VoiceSpec("kokoro_v1_0:bm_george", "en", "扩展 · 英文 George", 26, "bm_george"),
}

_SUPERTONIC_PACK_ID = "supertonic_3_multilang"
_SUPERTONIC_DEFAULT_VOICE = f"{_SUPERTONIC_PACK_ID}:0"
_SUPERTONIC_LANGUAGES: frozenset[str] = frozenset(
    {
        "en", "ko", "ja", "ar", "bg", "cs", "da", "de", "el", "es",
        "et", "fi", "fr", "hi", "hr", "hu", "id", "it", "lt", "lv",
        "nl", "pl", "pt", "ro", "ru", "sk", "sl", "sv", "tr", "uk", "vi",
    }
)
_SUPERTONIC_VOICE_SPECS: dict[str, VoiceSpec] = {
    f"{_SUPERTONIC_PACK_ID}:{sid}": VoiceSpec(
        f"{_SUPERTONIC_PACK_ID}:{sid}",
        "multi",
        f"多语 · Supertonic {sid + 1}",
        sid,
        str(sid),
    )
    for sid in range(10)
}
_BASE_VOICE_SPECS.update(_SUPERTONIC_VOICE_SPECS)

VOICE_CATALOG: dict[str, VoiceSpec] = dict(_BASE_VOICE_SPECS)

EXTRA_VOICE_PACKS: dict[str, VoicePack] = {
    "kokoro_v1_0": VoicePack(
        id="kokoro_v1_0",
        title="Kokoro v1.0 扩展音色包",
        description="4 个中文音色 + 6 个英文音色 · Apache-2.0 · 约 376 MB",
        license="Apache-2.0",
        source_url="https://huggingface.co/csukuangfj/kokoro-multi-lang-v1_0",
        directory=VOICE_LIBRARY_DIR / "kokoro_v1_0",
        base_url=KOKORO_V1_0_BASE_URL,
        file_sizes=KOKORO_V1_0_FILE_SIZES,
        voice_ids=tuple(
            voice_id
            for voice_id in _BASE_VOICE_SPECS
            if voice_id.startswith("kokoro_v1_0:")
        ),
    ),
    "supertonic_3_multilang": VoicePack(
        id="supertonic_3_multilang",
        title="Supertonic 3 多语种音色包（日/韩/俄/英等）",
        description="覆盖日、韩、俄、英等 31 种语言 · 10 个音色 · INT8 离线包（不支持中文）",
        license="Open Source (sherpa-onnx)",
        source_url="https://github.com/k2-fsa/sherpa-onnx/releases/tag/tts-models",
        directory=VOICE_LIBRARY_DIR / "supertonic_3_multilang",
        base_url="",
        voice_ids=tuple(_SUPERTONIC_VOICE_SPECS.keys()),
        engine="supertonic",
        archive_url=(
            "https://github.com/k2-fsa/sherpa-onnx/releases/download/"
            "tts-models/sherpa-onnx-supertonic-3-tts-int8-2026-05-11.tar.bz2"
        ),
    ),
    "piper_ru_irina": VoicePack(
        id="piper_ru_irina",
        title="Piper 俄语女声包（Irina）",
        description="俄语 Irina 中等音质 · 约 64 MB · 按需下载",
        license="MIT (Piper / sherpa-onnx)",
        source_url="https://github.com/k2-fsa/sherpa-onnx/releases/tag/tts-models",
        directory=VOICE_LIBRARY_DIR / "piper_ru_irina",
        base_url="",
        engine="vits",
        archive_url=(
            "https://github.com/k2-fsa/sherpa-onnx/releases/download/"
            "tts-models/vits-piper-ru_RU-irina-medium.tar.bz2"
        ),
    ),
}


def is_pack_installed(directory: Path) -> bool:
    return all(
        (directory / filename).is_file()
        and (directory / filename).stat().st_size > 0
        for filename in KOKORO_FILE_SIZES
    )


def is_voice_pack_installed(
    pack: VoicePack | str,
    library_dir: Path | None = None,
) -> bool:
    """Check whether a Kokoro, Supertonic, or Piper/VITS voice pack is installed."""

    if isinstance(pack, str):
        found = EXTRA_VOICE_PACKS.get(pack)
        if found is None:
            return is_pack_installed(Path(library_dir or VOICE_LIBRARY_DIR) / pack)
        pack = found
    directory = (
        Path(library_dir) / pack.id if library_dir is not None else pack.directory
    )
    if not directory.is_dir():
        return False
    if pack.engine == "supertonic":
        return (directory / "tts.json").is_file() and any(
            p.is_file() and p.stat().st_size > 0 for p in directory.glob("*.onnx")
        )
    if pack.engine == "vits":
        return (directory / "tokens.txt").is_file() and any(
            p.is_file() and p.stat().st_size > 0 for p in directory.glob("*.onnx")
        )
    return is_pack_installed(directory)


def is_backend_installed(voice_dir: Path | None = None) -> bool:
    return is_pack_installed(Path(voice_dir or DEFAULT_VOICE_DIR))


def is_melo_installed(model_dir: Path | None = None) -> bool:
    directory = Path(model_dir or MELO_MODEL_DIR)
    return all(
        (directory / filename).is_file()
        and (directory / filename).stat().st_size > 0
        for filename in MELO_REQUIRED_FILES
    )


def _pack_id(voice_id: str) -> str:
    prefix, separator, _speaker = voice_id.partition(":")
    if not separator or prefix == "kokoro":
        return DEFAULT_PACK_ID
    return prefix


def _pack_directory(
    pack_id: str,
    *,
    default_dir: Path | None = None,
    library_dir: Path | None = None,
) -> Path:
    if pack_id == DEFAULT_PACK_ID:
        return Path(default_dir or DEFAULT_VOICE_DIR)
    library = Path(library_dir or VOICE_LIBRARY_DIR)
    pack = EXTRA_VOICE_PACKS.get(pack_id)
    return library / (pack.id if pack else pack_id)


def _imported_packs(library_dir: Path | None = None) -> list[dict[str, Any]]:
    library = Path(library_dir or VOICE_LIBRARY_DIR)
    packs: list[dict[str, Any]] = []
    if not library.is_dir():
        return packs
    for manifest_path in sorted(library.glob("*/pack.json")):
        try:
            data = json.loads(manifest_path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        pack_id = str(data.get("id") or manifest_path.parent.name)
        if pack_id in EXTRA_VOICE_PACKS:
            continue
        directory = manifest_path.parent
        if not is_pack_installed(directory):
            continue
        data = dict(data)
        data["id"] = pack_id
        data["directory"] = directory
        packs.append(data)
    return packs


def list_imported_packs(library_dir: Path | None = None) -> list[dict[str, Any]]:
    return _imported_packs(library_dir)


def _imported_specs(pack: dict[str, Any]) -> list[VoiceSpec]:
    specs: list[VoiceSpec] = []
    pack_id = str(pack["id"])
    for item in pack.get("voices", []):
        name = str(item.get("speaker_name", "")).strip()
        if not name:
            continue
        language = str(item.get("language") or "en")
        label = str(
            item.get("label")
            or (
                f"导入 · 中文 · {name}"
                if language == "zh"
                else f"导入 · 英文 · {name}"
            )
        )
        specs.append(
            VoiceSpec(
                id=f"{pack_id}:{name}",
                language=language,
                label=label,
                speaker_id=int(item.get("speaker_id", 0)),
                speaker_name=name,
            )
        )
    return specs


def _find_voice_spec(
    voice_id: str, library_dir: Path | None = None
) -> VoiceSpec | None:
    spec = _BASE_VOICE_SPECS.get(voice_id)
    if spec is not None:
        return spec
    pack_id = _pack_id(voice_id)
    for pack in _imported_packs(library_dir):
        if pack["id"] != pack_id:
            continue
        for candidate in _imported_specs(pack):
            if candidate.id == voice_id:
                return candidate
    return None


def installed_sapi_voices(language: str) -> list[tuple[str, str]]:
    """List selectable SAPI5 voices already installed on Windows."""

    if sys.platform != "win32":
        return []
    import winreg

    wanted_lcid = {"zh": 0x0804, "en": 0x0409}.get(language)
    roots = (
        (winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\Microsoft\Speech\Voices\Tokens"),
        (
            winreg.HKEY_LOCAL_MACHINE,
            r"SOFTWARE\WOW6432Node\Microsoft\Speech\Voices\Tokens",
        ),
    )
    seen: set[str] = set()
    found: list[tuple[str, str]] = []
    for root, path in roots:
        try:
            key = winreg.OpenKey(root, path)
        except OSError:
            continue
        with key:
            index = 0
            while True:
                try:
                    subkey_name = winreg.EnumKey(key, index)
                    index += 1
                except OSError:
                    break
                try:
                    with winreg.OpenKey(key, subkey_name) as token:
                        display, _ = winreg.QueryValueEx(token, "")
                        lcid: int | None = None
                        try:
                            with winreg.OpenKey(token, "Attributes") as attrs:
                                raw_language, _ = winreg.QueryValueEx(
                                    attrs, "Language"
                                )
                            if isinstance(raw_language, int):
                                lcid = raw_language
                            elif isinstance(raw_language, str) and raw_language:
                                try:
                                    lcid = int(raw_language, 16)
                                except ValueError:
                                    pass
                        except OSError:
                            pass
                        if lcid is None:
                            lowered = str(display).casefold()
                            if "chinese" in lowered or "中文" in str(display):
                                lcid = 0x0804
                            elif "english" in lowered or "英语" in str(display):
                                lcid = 0x0409
                        if wanted_lcid is not None and lcid != wanted_lcid:
                            continue
                        friendly = str(display).split(" - ", 1)[0].strip()
                        if not friendly or friendly in seen:
                            continue
                        seen.add(friendly)
                        short = friendly.replace("Microsoft ", "")
                        found.append((f"sapi:{friendly}", f"系统语音 · {short}"))
                except OSError:
                    continue
    return sorted(found, key=lambda item: item[1])


def available_voice_choices(
    voice_dir: Path,
    language: str,
    voice_library_dir: Path | None = None,
) -> list[tuple[str, str]]:
    default_dir = Path(voice_dir or DEFAULT_VOICE_DIR)
    library = Path(voice_library_dir or VOICE_LIBRARY_DIR)
    choices: list[tuple[str, str]] = []
    if is_pack_installed(default_dir):
        choices.extend(
            (voice_id, spec.label)
            for voice_id, spec in _BASE_VOICE_SPECS.items()
            if voice_id.startswith("kokoro:") and spec.language == language
        )
    for pack in EXTRA_VOICE_PACKS.values():
        if not is_voice_pack_installed(pack, library_dir=library):
            continue
        if pack.engine == "supertonic":
            if language in _SUPERTONIC_LANGUAGES:
                choices.extend(
                    (voice_id, _BASE_VOICE_SPECS[voice_id].label)
                    for voice_id in pack.voice_ids
                )
            continue
        if pack.engine != "kokoro":
            continue
        choices.extend(
            (voice_id, _BASE_VOICE_SPECS[voice_id].label)
            for voice_id in pack.voice_ids
            if _BASE_VOICE_SPECS[voice_id].language == language
        )
    for pack in _imported_packs(library):
        choices.extend(
            (spec.id, spec.label)
            for spec in _imported_specs(pack)
            if spec.language == language
        )
    choices.append((SAPI_VOICE, SAPI_LABEL))
    choices.extend(installed_sapi_voices(language))
    return choices


def available_unified_voice_choices(
    voice_dir: Path,
    voice_library_dir: Path | None = None,
) -> list[tuple[str, str]]:
    """All neural voices that can speak both languages, plus one SAPI fallback."""

    choices: list[tuple[str, str]] = [
        (AUTO_VOICE, AUTO_VOICE_LABEL)
    ]
    seen: set[str] = set()
    for language in ("zh", "en"):
        for voice_id, label in available_voice_choices(
            voice_dir, language, voice_library_dir
        ):
            if voice_id == SAPI_VOICE or voice_id.startswith("sapi:"):
                continue
            if voice_id in seen:
                continue
            seen.add(voice_id)
            choices.append((voice_id, label))
    choices.append((SAPI_VOICE, "系统语音（按语言自动）"))
    return choices


def default_voice(language: str, voice_dir: Path) -> str:
    preferred = DEFAULT_VOICES.get(language)
    if preferred and is_pack_installed(Path(voice_dir)):
        return preferred
    return SAPI_VOICE


def _download_files(
    target_dir: Path,
    base_url: str,
    file_sizes: dict[str, int],
    progress: Callable[[str], None] | None,
) -> list[Path]:
    import requests

    target_dir.mkdir(parents=True, exist_ok=True)
    written: list[Path] = []
    files = {**file_sizes, "LICENSE": KOKORO_LICENSE_SIZE}
    for filename, expected_size in files.items():
        destination = target_dir / filename
        if destination.is_file() and destination.stat().st_size == expected_size:
            if progress:
                progress(f"已存在 {filename}")
            written.append(destination)
            continue
        if progress:
            progress(f"下载 {filename}")
        part = destination.with_suffix(destination.suffix + ".part")
        with requests.get(
            base_url + filename,
            stream=True,
            timeout=(15, 120),
        ) as response:
            response.raise_for_status()
            with part.open("wb") as handle:
                for chunk in response.iter_content(chunk_size=1024 * 1024):
                    if chunk:
                        handle.write(chunk)
        if part.stat().st_size != expected_size:
            part.unlink(missing_ok=True)
            raise RuntimeError(f"音色模型文件大小不符: {filename}")
        part.replace(destination)
        written.append(destination)
    return written


def prepare_voices(
    voice_dir: Path | None = None,
    progress: Callable[[str], None] | None = None,
) -> list[Path]:
    """Download the Apache-2.0 Kokoro multi-language default model files."""

    return _download_files(
        Path(voice_dir or DEFAULT_VOICE_DIR),
        KOKORO_BASE_URL,
        KOKORO_FILE_SIZES,
        progress,
    )


def _download_tar_bz2_pack(
    target: Path,
    archive_url: str,
    progress: Callable[[str], None] | None = None,
) -> Path:
    """Download and safely extract a .tar.bz2 sherpa-onnx voice pack."""

    target.parent.mkdir(parents=True, exist_ok=True)
    if progress:
        progress("正在连接下载源...")
    with tempfile.NamedTemporaryFile(
        prefix=f"{target.name}-",
        suffix=".tar.bz2",
        dir=target.parent,
        delete=False,
    ) as tmp:
        archive_path = Path(tmp.name)
    staging_dir: Path | None = None
    try:
        request = urllib.request.Request(archive_url, headers={"User-Agent": "LingYi"})
        received = 0
        last_mb = -1
        with urllib.request.urlopen(request, timeout=60) as response, archive_path.open("wb") as out:
            total = int(response.headers.get("Content-Length") or 0)
            while chunk := response.read(256 * 1024):
                out.write(chunk)
                received += len(chunk)
                cur_mb = received // (1024 * 1024)
                if progress and cur_mb != last_mb:
                    last_mb = cur_mb
                    if total > 0:
                        pct = min(100, int(100 * received / total))
                        progress(f"下载中 {received / 1024**2:.1f} / {total / 1024**2:.1f} MB ({pct}%)")
                    else:
                        progress(f"下载中 {received / 1024**2:.1f} MB")
        if progress:
            progress("正在解压音色包...")
        staging_dir = Path(tempfile.mkdtemp(prefix=f".{target.name}-extract-", dir=target.parent))
        root_resolved = staging_dir.resolve()
        with tarfile.open(archive_path, "r:bz2") as archive:
            members = archive.getmembers()
            for member in members:
                if member.issym() or member.islnk() or member.isdev():
                    raise RuntimeError("音色包包含不安全的链接或设备文件")
                dest = (staging_dir / member.name).resolve()
                if not str(dest).startswith(str(root_resolved) + os.sep) and dest != root_resolved:
                    raise RuntimeError("音色包包含越界路径")
            archive.extractall(staging_dir, members=members)
        children = [item for item in staging_dir.iterdir()]
        extracted_root = (
            children[0] if len(children) == 1 and children[0].is_dir() else staging_dir
        )
        if target.exists():
            shutil.rmtree(target)
        shutil.move(str(extracted_root), str(target))
        if progress:
            progress("已安装")
        return target
    finally:
        archive_path.unlink(missing_ok=True)
        if staging_dir is not None and staging_dir.exists():
            shutil.rmtree(staging_dir, ignore_errors=True)


def download_voice_pack(
    pack_id: str,
    voice_library_dir: Path | None = None,
    progress: Callable[[str], None] | None = None,
) -> Path:
    pack = EXTRA_VOICE_PACKS.get(pack_id)
    if pack is None:
        raise ValueError(f"未知音色包: {pack_id}")
    library = Path(voice_library_dir or VOICE_LIBRARY_DIR)
    target = library / pack.id
    if pack.archive_url:
        return _download_tar_bz2_pack(target, pack.archive_url, progress)
    _download_files(target, pack.base_url, pack.file_sizes, progress)
    return target


def _speakers_from_onnx(model_path: Path) -> list[tuple[int, str]]:
    try:
        import onnxruntime as ort
    except ImportError as exc:
        raise RuntimeError("缺少 onnxruntime，无法读取音色包") from exc
    session = ort.InferenceSession(
        str(model_path), providers=["CPUExecutionProvider"]
    )
    metadata = session.get_modelmeta().custom_metadata_map
    speakers: list[tuple[int, str]] = []
    if metadata.get("id2speaker"):
        for token in metadata["id2speaker"].split(","):
            match = re.match(r"\s*(\d+)->(.+?)\s*$", token)
            if match:
                speakers.append((int(match.group(1)), match.group(2).strip()))
    elif metadata.get("speaker_names"):
        for index, name in enumerate(metadata["speaker_names"].split(",")):
            if name.strip():
                speakers.append((index, name.strip()))
    elif metadata.get("speaker2id"):
        for token in metadata["speaker2id"].split(","):
            match = re.match(r"\s*(.+?)->(\d+)\s*$", token)
            if match:
                speakers.append((int(match.group(2)), match.group(1).strip()))
    if not speakers:
        raise RuntimeError("无法识别音色包中的说话人列表")
    return sorted(speakers)


def _infer_language(speaker_name: str) -> str:
    name = speaker_name.casefold()
    if name.startswith(("zf_", "zm_")) or "zh" in name or "cn" in name:
        return "zh"
    return "en"


def import_voice_pack(
    zip_path: Path,
    voice_library_dir: Path | None = None,
    progress: Callable[[str], None] | None = None,
) -> str:
    """Import a Kokoro-compatible ZIP downloaded from GitHub/HuggingFace."""

    source = Path(zip_path)
    if not source.is_file():
        raise FileNotFoundError(f"找不到音色包: {source}")
    library = Path(voice_library_dir or VOICE_LIBRARY_DIR)
    library.mkdir(parents=True, exist_ok=True)
    temp_root = library / f"_import_{uuid.uuid4().hex}"
    temp_root.mkdir(parents=True, exist_ok=False)
    pack_id = f"imported_{time.strftime('%Y%m%d_%H%M%S')}_{uuid.uuid4().hex[:6]}"
    final_dir = library / pack_id
    try:
        with zipfile.ZipFile(source) as archive:
            members = archive.infolist()
            total_size = sum(member.file_size for member in members)
            if total_size > 4_000_000_000:
                raise RuntimeError("音色包解压后超过 4GB，已拒绝导入")
            if progress:
                progress("正在解压音色包...")
            root_resolved = temp_root.resolve()
            for member in members:
                destination = (temp_root / member.filename).resolve()
                if not str(destination).startswith(str(root_resolved) + os.sep):
                    raise RuntimeError("音色包包含不安全的路径")
                if member.is_dir():
                    destination.mkdir(parents=True, exist_ok=True)
                    continue
                destination.parent.mkdir(parents=True, exist_ok=True)
                with archive.open(member) as src, destination.open("wb") as dst:
                    shutil.copyfileobj(src, dst)
        found: dict[str, Path] = {}
        for filename in KOKORO_FILE_SIZES:
            matches = sorted(
                temp_root.rglob(filename), key=lambda path: len(path.parts)
            )
            if matches:
                found[filename] = matches[0]
        missing = [name for name in KOKORO_FILE_SIZES if name not in found]
        if missing:
            raise RuntimeError(
                "不是 Kokoro 兼容音色包，缺少: " + ", ".join(missing)
            )
        final_dir.mkdir(parents=True, exist_ok=False)
        for filename, path in found.items():
            shutil.move(str(path), str(final_dir / filename))
        license_matches = sorted(
            temp_root.rglob("LICENSE"), key=lambda path: len(path.parts)
        )
        if license_matches:
            shutil.copyfile(license_matches[0], final_dir / "LICENSE")
        if progress:
            progress("正在读取音色列表...")
        voices = []
        for speaker_id, speaker_name in _speakers_from_onnx(
            final_dir / "model.onnx"
        ):
            language = _infer_language(speaker_name)
            prefix = "中文" if language == "zh" else "英文"
            voices.append(
                {
                    "speaker_id": speaker_id,
                    "speaker_name": speaker_name,
                    "language": language,
                    "label": f"导入 · {prefix} · {speaker_name}",
                }
            )
        manifest = {
            "id": pack_id,
            "title": f"本地导入 · {source.stem}",
            "license": "查看音色包内的 LICENSE 文件",
            "source": str(source),
            "voices": voices,
        }
        (final_dir / "pack.json").write_text(
            json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8"
        )
        return pack_id
    except Exception:
        if final_dir.exists():
            shutil.rmtree(final_dir, ignore_errors=True)
        raise
    finally:
        shutil.rmtree(temp_root, ignore_errors=True)


class LocalVoiceSynthesizer:
    """Use local Kokoro neural voices from multiple packs, with SAPI fallback."""

    def __init__(
        self,
        voice_dir: Path | None = None,
        *,
        voice_library_dir: Path | None = None,
        melo_dir: Path | None = None,
        sapi: Any = None,
        tts_loader: Callable[[Path], Any] | None = None,
        volc_tts: Any = None,
    ):
        self.voice_dir = Path(voice_dir or DEFAULT_VOICE_DIR)
        self.voice_library_dir = Path(voice_library_dir or VOICE_LIBRARY_DIR)
        self.melo_dir = Path(
            melo_dir or (self.voice_dir.parent / "melo-tts-zh_en")
        )
        self._sapi = sapi or WindowsSapiSynthesizer()
        self._tts_loader = tts_loader
        self._volc_tts = volc_tts
        self._tts_cache: dict[str, Any] = {}
        self._lock = threading.RLock()

    def _load_tts(self, pack_dir: Path) -> Any:
        key = str(pack_dir.resolve())
        if key in self._tts_cache:
            return self._tts_cache[key]
        if self._tts_loader is not None:
            tts = self._tts_loader(pack_dir)
        else:
            try:
                import sherpa_onnx
            except ImportError as exc:
                raise RuntimeError(
                    "缺少 sherpa-onnx，请先运行 scripts\\setup.ps1"
                ) from exc
            lexicon_paths = [
                pack_dir / filename
                for filename in (
                    "lexicon-us-en.txt",
                    "lexicon-gb-en.txt",
                    "lexicon-zh.txt",
                )
            ]
            if pack_dir == self.voice_dir:
                lexicon_paths.append(KOKORO_GAME_LEXICON)
            lexicon = ",".join(map(str, lexicon_paths))
            config = sherpa_onnx.OfflineTtsConfig(
                model=sherpa_onnx.OfflineTtsModelConfig(
                    kokoro=sherpa_onnx.OfflineTtsKokoroModelConfig(
                        model=str(pack_dir / "model.onnx"),
                        voices=str(pack_dir / "voices.bin"),
                        tokens=str(pack_dir / "tokens.txt"),
                        lexicon=lexicon,
                    ),
                    num_threads=2,
                    debug=False,
                    provider="cpu",
                ),
                max_num_sentences=1,
            )
            if not config.validate():
                raise RuntimeError("Kokoro 本地语音模型配置无效")
            tts = sherpa_onnx.OfflineTts(config)
        self._tts_cache[key] = tts
        return tts

    def _load_melo_tts(self) -> Any:
        key = f"melo:{self.melo_dir.resolve()}"
        if key in self._tts_cache:
            return self._tts_cache[key]
        if self._tts_loader is not None:
            tts = self._tts_loader(self.melo_dir)
        else:
            try:
                import sherpa_onnx
            except ImportError as exc:
                raise RuntimeError(
                    "缺少 sherpa-onnx，请先运行 scripts\\setup.ps1"
                ) from exc
            rule_fsts = ",".join(
                str(self.melo_dir / filename)
                for filename in (
                    "date.fst",
                    "phone.fst",
                    "number.fst",
                    "new_heteronym.fst",
                )
                if (self.melo_dir / filename).is_file()
            )
            config = sherpa_onnx.OfflineTtsConfig(
                model=sherpa_onnx.OfflineTtsModelConfig(
                    vits=sherpa_onnx.OfflineTtsVitsModelConfig(
                        model=str(self.melo_dir / "model.onnx"),
                        lexicon=str(self.melo_dir / "lexicon.txt"),
                        tokens=str(self.melo_dir / "tokens.txt"),
                    ),
                    num_threads=2,
                    debug=False,
                    provider="cpu",
                ),
                rule_fsts=rule_fsts,
                max_num_sentences=1,
            )
            if not config.validate():
                raise RuntimeError("MeloTTS 本地语音模型配置无效")
            tts = sherpa_onnx.OfflineTts(config)
        self._tts_cache[key] = tts
        return tts

    @staticmethod
    def _write_generated_audio(audio: Any, output_path: Path) -> Path:
        samples = np.asarray(audio.samples, dtype=np.float32)
        pcm = np.rint(np.clip(samples, -1.0, 1.0) * 32767).astype("<i2")
        output_path.parent.mkdir(parents=True, exist_ok=True)
        with wave.open(str(output_path), "wb") as wav_file:
            wav_file.setnchannels(1)
            wav_file.setsampwidth(2)
            wav_file.setframerate(int(audio.sample_rate))
            wav_file.writeframes(pcm.tobytes())
        return output_path

    def _load_supertonic_tts(self, pack_dir: Path) -> Any:
        key = f"supertonic:{pack_dir.resolve()}"
        if key in self._tts_cache:
            return self._tts_cache[key]
        if self._tts_loader is not None:
            tts = self._tts_loader(pack_dir)
        else:
            try:
                import sherpa_onnx
            except ImportError as exc:
                raise RuntimeError(
                    "缺少 sherpa-onnx，请先运行 scripts\\setup.ps1"
                ) from exc
            config = sherpa_onnx.OfflineTtsConfig(
                model=sherpa_onnx.OfflineTtsModelConfig(
                    supertonic=sherpa_onnx.OfflineTtsSupertonicModelConfig(
                        duration_predictor=str(pack_dir / "duration_predictor.int8.onnx"),
                        text_encoder=str(pack_dir / "text_encoder.int8.onnx"),
                        vector_estimator=str(pack_dir / "vector_estimator.int8.onnx"),
                        vocoder=str(pack_dir / "vocoder.int8.onnx"),
                        tts_json=str(pack_dir / "tts.json"),
                        unicode_indexer=str(pack_dir / "unicode_indexer.bin"),
                        voice_style=str(pack_dir / "voice.bin"),
                    ),
                    num_threads=4,
                    debug=False,
                    provider="cpu",
                ),
            )
            if not config.validate():
                raise RuntimeError("Supertonic 3 本地语音模型配置无效")
            tts = sherpa_onnx.OfflineTts(config)
        self._tts_cache[key] = tts
        return tts

    def _synthesize_supertonic(
        self, text: str, lang: str, sid: int, output_path: Path
    ) -> Path:
        pack_dir = self.voice_library_dir / _SUPERTONIC_PACK_ID
        with self._lock:
            tts = self._load_supertonic_tts(pack_dir)
            if self._tts_loader is not None:
                audio = tts.generate(text, sid=sid, speed=1.0)
            else:
                import sherpa_onnx

                gen_cfg = sherpa_onnx.GenerationConfig()
                gen_cfg.sid = max(0, min(9, int(sid)))
                gen_cfg.speed = 1.0
                gen_cfg.num_steps = 5
                gen_cfg.extra = {"lang": lang}
                audio = tts.generate(text, gen_cfg)
        return self._write_generated_audio(audio, output_path)

    def synthesize(
        self,
        text: str,
        language: str,
        output_path: Path,
        voice: str | None = None,
    ) -> Path:
        output_path = Path(output_path)
        if self._volc_tts is not None and not (voice and voice.startswith("sapi:")):
            try:
                return self._volc_tts.synthesize(text, language, output_path, voice)
            except Exception as exc:
                logging.getLogger(__name__).warning(
                    "火山引擎 TTS 失败，已回退本地音色: %s", exc
                )
        lang = (language or "").strip().lower().split("-", 1)[0]
        fallback_voice = None if (voice and voice.startswith("volc:")) else voice
        voice_id = fallback_voice or default_voice(language, self.voice_dir)
        if voice_id == MELO_VOICE and is_melo_installed(self.melo_dir):
            with self._lock:
                tts = self._load_melo_tts()
                audio = tts.generate(text, sid=0, speed=1.0)
            return self._write_generated_audio(audio, output_path)
        supertonic_installed = is_voice_pack_installed(
            _SUPERTONIC_PACK_ID, self.voice_library_dir
        )
        if (
            supertonic_installed
            and lang in _SUPERTONIC_LANGUAGES
            and voice_id.startswith(f"{_SUPERTONIC_PACK_ID}:")
        ):
            raw_sid = voice_id.partition(":")[2]
            sid = int(raw_sid) if raw_sid.isdigit() else 0
            return self._synthesize_supertonic(text, lang, sid, output_path)
        if (
            supertonic_installed
            and lang in _SUPERTONIC_LANGUAGES
            and lang not in {"zh", "en"}
            and (voice_id in {AUTO_VOICE, SAPI_VOICE} or not voice_id.startswith("sapi:"))
        ):
            return self._synthesize_supertonic(text, lang, 0, output_path)
        spec = _find_voice_spec(voice_id, self.voice_library_dir)
        pack_dir = _pack_directory(
            _pack_id(voice_id),
            default_dir=self.voice_dir,
            library_dir=self.voice_library_dir,
        )
        if (
            spec is not None
            and voice_id != SAPI_VOICE
            and not voice_id.startswith("sapi:")
            and is_pack_installed(pack_dir)
        ):
            with self._lock:
                tts = self._load_tts(pack_dir)
                audio = tts.generate(text, sid=spec.speaker_id, speed=1.0)
            return self._write_generated_audio(audio, output_path)
        return self._sapi.synthesize(text, language, output_path, fallback_voice)

    def close(self) -> None:
        with self._lock:
            self._tts_cache.clear()
        if self._volc_tts is not None:
            close_volc = getattr(self._volc_tts, "close", None)
            if callable(close_volc):
                try:
                    close_volc()
                except Exception:
                    pass
        self._sapi.close()
