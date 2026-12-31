"""Update the Windows portable build from its official GitHub release."""

from __future__ import annotations

import ctypes
import hashlib
import http.client
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import urllib.request
import zipfile
from collections.abc import Callable
from pathlib import Path


REPOSITORY = "bukeyishiximeng-glitch/lingyi"
RELEASE_API = f"https://api.github.com/repos/{REPOSITORY}/releases/latest"
LATEST_MANIFEST_URL = f"https://github.com/{REPOSITORY}/releases/latest/download/latest.json"
VERSION_PATTERN = r"\d+\.\d+\.\d+"
MAX_PACKAGE_SIZE = 2 * 1024**3
MAX_EXTRACTED_SIZE = 8 * 1024**3


def _has_local_core_models(app_dir: Path) -> bool:
    """Return True when the local install holds real offline core model weights."""

    models_dir = app_dir / "_internal" / "models"
    whisper_small = models_dir / "whisper" / "models--Systran--faster-whisper-small"
    has_whisper = whisper_small.is_dir() and any(
        p.is_file() and p.stat().st_size > 0
        for p in whisper_small.rglob("model.bin")
    )
    argos_packages = models_dir / "argos" / "argos-packages"
    has_en_zh = argos_packages.is_dir() and any(
        p.is_file() and p.stat().st_size > 0
        for p in argos_packages.glob("translate-en_zh*/model/model.bin")
    )
    has_zh_en = argos_packages.is_dir() and any(
        p.is_file() and p.stat().st_size > 0
        for p in argos_packages.glob("translate-zh_en*/model/model.bin")
    )
    return has_whisper and has_en_zh and has_zh_en


def _select_update_asset(
    version: str,
    tag: str,
    assets: list[dict],
    prefer_lite: bool,
) -> tuple[str, str, str, int] | None:
    candidate_names = (
        (f"LingYi-{version}-win64-lite.zip", f"LingYi-{version}-win64.zip")
        if prefer_lite
        else (f"LingYi-{version}-win64.zip",)
    )
    for name in candidate_names:
        expected_url = f"https://github.com/{REPOSITORY}/releases/download/{tag}/{name}"
        for asset in assets:
            if not isinstance(asset, dict):
                continue
            digest = str(asset.get("digest") or "")
            raw_sha = str(asset.get("sha256") or "")
            if not digest and raw_sha:
                digest = f"sha256:{raw_sha.lower()}"
            asset_url = str(asset.get("browser_download_url") or asset.get("url") or "")
            state = str(asset.get("state") or "uploaded")
            size = asset.get("size")
            if (
                asset.get("name") == name
                and asset_url == expected_url
                and state == "uploaded"
                and re.fullmatch(r"sha256:[a-f0-9]{64}", digest.lower())
                and isinstance(size, int)
                and 0 < size <= MAX_PACKAGE_SIZE
            ):
                return version, expected_url, digest[7:].lower(), size
    return None


def latest_update(
    current_version: str,
    prefer_lite: bool = False,
) -> tuple[str, str, str, int] | None:
    # Prefer latest.json hosted on GitHub Releases to avoid api.github.com rate limits.
    try:
        manifest_req = urllib.request.Request(
            LATEST_MANIFEST_URL, headers={"User-Agent": "LingYi"}
        )
        with urllib.request.urlopen(manifest_req, timeout=10) as response:
            manifest = json.loads(response.read(256 * 1024))
        tag = str(manifest.get("tag_name") or "")
        if not tag and manifest.get("version"):
            tag = f"v{manifest['version']}"
        if re.fullmatch("v" + VERSION_PATTERN, tag):
            version = tag[1:]
            if tuple(map(int, version.split("."))) <= tuple(
                map(int, current_version.split("."))
            ):
                return None
            return _select_update_asset(
                version, tag, manifest.get("assets") or [], prefer_lite
            )
    except (OSError, ValueError, KeyError, TypeError, http.client.HTTPException):
        pass

    request = urllib.request.Request(RELEASE_API, headers={"User-Agent": "LingYi"})
    with urllib.request.urlopen(request, timeout=10) as response:
        release = json.loads(response.read(1024 * 1024))
    tag = release["tag_name"]
    if release.get("draft") or release.get("prerelease"):
        return None
    if not re.fullmatch("v" + VERSION_PATTERN, tag):
        return None
    version = tag[1:]
    if tuple(map(int, version.split("."))) <= tuple(map(int, current_version.split("."))):
        return None
    return _select_update_asset(version, tag, release.get("assets") or [], prefer_lite)


def extract_update(archive: Path, target: Path, version: str) -> None:
    with zipfile.ZipFile(archive) as package:
        entries = package.infolist()
        if sum(entry.file_size for entry in entries) > MAX_EXTRACTED_SIZE:
            raise ValueError("更新包解压体积超限")
        for entry in entries:
            name = entry.filename.rstrip("/")
            parts = name.split("/")
            if (
                parts[0] != "LingYi"
                or any(
                    part in {"", ".", ".."}
                    or part.endswith((".", " "))
                    or re.search(r'[<>:"\\|?*\x00-\x1f]', part)
                    or os.path.isreserved(part)
                    for part in parts
                )
            ):
                raise ValueError("更新包包含无效路径")
            path = target.joinpath(*parts)
            if entry.is_dir():
                path.mkdir(parents=True, exist_ok=True)
            else:
                path.parent.mkdir(parents=True, exist_ok=True)
                with package.open(entry) as source, path.open("xb") as output:
                    shutil.copyfileobj(source, output)
    app = target / "LingYi"
    if not (app / "LingYi.exe").is_file() or (
        app / "_internal" / "release-version.txt"
    ).read_text(encoding="ascii").strip() != version:
        raise ValueError("更新包版本或目录结构不正确")


def stage_update(
    update: tuple[str, str, str, int],
    destination: Path,
    on_progress: Callable[[str, int, int], None] | None = None,
) -> Path:
    version, url, expected_digest, expected_size = update
    with tempfile.TemporaryDirectory(prefix=".lingyi-update-", dir=destination.parent) as directory:
        staging = Path(directory)
        archive = staging / "update.zip"
        digest = hashlib.sha256()
        received = 0
        reported_percent = 0
        if on_progress:
            on_progress("downloading", received, expected_size)
        with urllib.request.urlopen(url, timeout=30) as source, archive.open("wb") as output:
            while block := source.read(1024 * 1024):
                received += len(block)
                if received > expected_size:
                    raise ValueError("更新包大小与发布记录不符")
                digest.update(block)
                output.write(block)
                percent = 100 * received // expected_size
                if on_progress and percent > reported_percent:
                    on_progress("downloading", received, expected_size)
                    reported_percent = percent
        if on_progress:
            on_progress("verifying", received, expected_size)
        if received != expected_size or digest.hexdigest() != expected_digest:
            raise ValueError("更新包 SHA-256 校验失败")
        extracted = staging / "extracted"
        if on_progress:
            on_progress("extracting", received, expected_size)
        extract_update(archive, extracted, version)
        extracted.rename(destination)
    return destination / "LingYi"


class PortableUpdater:
    def __init__(self, app_dir: Path):
        self.app_dir = app_dir
        self.pending: Path | None = None
        self._status: dict[str, str | int] = {}

    def get_status(self) -> dict[str, str | int]:
        return self._status.copy()

    @staticmethod
    def message(body: str, flags: int) -> int:
        return ctypes.windll.user32.MessageBoxW(None, body, "聆译 · 软件更新", flags | 0x40000)

    def start(self) -> None:
        if sys.platform == "win32" and getattr(sys, "frozen", False):
            threading.Thread(target=self._check, daemon=True).start()

    def _check(self) -> None:
        try:
            version = (self.app_dir / "_internal" / "release-version.txt").read_text(
                encoding="ascii"
            ).strip()
            if not re.fullmatch(VERSION_PATTERN, version):
                return
            update = latest_update(
                version,
                prefer_lite=_has_local_core_models(self.app_dir),
            )
        except (OSError, ValueError, KeyError, TypeError, http.client.HTTPException):
            return
        if update is None:
            return
        version, url, _, size = update
        prompt = (
            f"发现 {version} 精简更新包，下载约 {size / 1024**2:.0f} MiB（保留本地模型）。现在下载？"
            if url.endswith("-lite.zip")
            else f"发现 {version}，下载约 {size / 1024**2:.0f} MiB。现在下载？"
        )
        if self.message(prompt, 0x24) != 6:
            return
        def report(phase: str, received: int, total: int) -> None:
            self._status = {
                "phase": phase, "version": version, "received": received, "total": total,
            }

        workspace = None
        try:
            workspace = Path(tempfile.mkdtemp(prefix=".lingyi-update-", dir=self.app_dir))
            self.pending = stage_update(update, workspace / "ready", report)
        except (
            OSError,
            ValueError,
            zipfile.BadZipFile,
            RuntimeError,
            http.client.HTTPException,
        ) as error:
            if workspace is not None:
                shutil.rmtree(workspace, ignore_errors=True)
            report("failed", 0, size)
            self.message(f"更新未完成。\n{error}", 0x30)
            return
        report("ready", size, size)
        self.message("新版本已下载并验证。关闭聆译后将在原位置更新并重新打开。", 0x40)

    def launch_pending(self) -> None:
        if self.pending is None:
            return
        old = self.app_dir / "_internal"
        new = self.pending / "_internal"
        workspace = self.pending.parents[1]
        try:
            for relative in ("config", "models/voices", "recordings"):
                source = old / relative
                if source.is_dir():
                    shutil.copytree(
                        source, new / relative, dirs_exist_ok=True,
                        ignore=shutil.ignore_patterns("webview"),
                    )
            old_models = old / "models"
            new_models = new / "models"
            if old_models.is_dir():
                for entry in old_models.iterdir():
                    if entry.is_dir() and not (new_models / entry.name).exists():
                        shutil.copytree(
                            entry,
                            new_models / entry.name,
                            dirs_exist_ok=True,
                        )
            # Merge extra user-installed packages/models when updating with a full release.
            for sub_relative in ("models/argos/argos-packages", "models/whisper"):
                old_sub = old / sub_relative
                new_sub = new / sub_relative
                if not old_sub.is_dir():
                    continue
                for src_file in old_sub.rglob("*"):
                    if not src_file.is_file():
                        continue
                    rel = src_file.relative_to(old_sub)
                    dest_file = new_sub / rel
                    if not dest_file.exists():
                        dest_file.parent.mkdir(parents=True, exist_ok=True)
                        shutil.copy2(src_file, dest_file)
            helper = workspace / "apply-update.ps1"
            script = (old / "scripts" / "apply_update.ps1").read_text(encoding="utf-8")
            helper.write_text(script, encoding="utf-8-sig")
            version = (old / "release-version.txt").read_text(encoding="ascii").strip()
            powershell = Path(os.environ["SystemRoot"]) / "System32/WindowsPowerShell/v1.0/powershell.exe"
            environment = {**os.environ, "PYINSTALLER_RESET_ENVIRONMENT": "1"}
            subprocess.Popen(
                [
                    str(powershell), "-NoLogo", "-NoProfile", "-NonInteractive",
                    "-ExecutionPolicy", "Bypass", "-File", str(helper),
                    "-OwnerPid", str(os.getpid()), "-ExpectedVersion", version,
                ],
                cwd=workspace, env=environment, creationflags=subprocess.CREATE_NO_WINDOW,
            )
        except OSError as error:
            shutil.rmtree(workspace, ignore_errors=True)
            self.message(f"无法准备原地更新。\n{error}", 0x30)
