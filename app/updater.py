"""Update the Windows portable build from its official GitHub release."""

from __future__ import annotations

import ctypes
import hashlib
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
from pathlib import Path


REPOSITORY = "bukeyishiximeng-glitch/lingyi"
RELEASE_API = f"https://api.github.com/repos/{REPOSITORY}/releases/latest"
VERSION_PATTERN = r"\d+\.\d+\.\d+"
MAX_PACKAGE_SIZE = 2 * 1024**3
MAX_EXTRACTED_SIZE = 8 * 1024**3


def latest_update(current_version: str) -> tuple[str, str, str, int] | None:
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
    name = f"LingYi-{version}-win64.zip"
    url = f"https://github.com/{REPOSITORY}/releases/download/{tag}/{name}"
    for asset in release["assets"]:
        digest = asset.get("digest") or ""
        size = asset.get("size")
        if (
            asset.get("name") == name
            and asset.get("browser_download_url") == url
            and asset.get("state") == "uploaded"
            and re.fullmatch(r"sha256:[a-f0-9]{64}", digest)
            and isinstance(size, int)
            and 0 < size <= MAX_PACKAGE_SIZE
        ):
            return version, url, digest[7:], size
    return None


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


def stage_update(update: tuple[str, str, str, int], destination: Path) -> Path:
    version, url, expected_digest, expected_size = update
    with tempfile.TemporaryDirectory(prefix=".lingyi-update-", dir=destination.parent) as directory:
        staging = Path(directory)
        archive = staging / "update.zip"
        digest = hashlib.sha256()
        received = 0
        with urllib.request.urlopen(url, timeout=30) as source, archive.open("wb") as output:
            while block := source.read(1024 * 1024):
                received += len(block)
                if received > expected_size:
                    raise ValueError("更新包大小与发布记录不符")
                digest.update(block)
                output.write(block)
        if received != expected_size or digest.hexdigest() != expected_digest:
            raise ValueError("更新包 SHA-256 校验失败")
        extracted = staging / "extracted"
        extract_update(archive, extracted, version)
        extracted.rename(destination)
    return destination / "LingYi"


class PortableUpdater:
    def __init__(self, app_dir: Path):
        self.app_dir = app_dir
        self.pending: Path | None = None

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
            update = latest_update(version)
        except (OSError, ValueError, KeyError, TypeError):
            return
        if update is None:
            return
        version, _, _, size = update
        if self.message(f"发现 {version}，下载约 {size / 1024**2:.0f} MiB。现在下载？", 0x24) != 6:
            return
        old_parent = self.app_dir.parent
        release_parent = old_parent.parent if re.fullmatch(
            r"LingYi-" + VERSION_PATTERN + "-win64", old_parent.name
        ) else old_parent
        destination = release_parent / f"LingYi-{version}-win64"
        if destination.exists():
            self.message("新版本目录已存在。请检查该目录中的聆译。", 0x40)
            return
        try:
            self.pending = stage_update(update, destination)
        except (OSError, ValueError, zipfile.BadZipFile, RuntimeError) as error:
            self.message(f"更新未完成。\n{error}", 0x30)
            return
        self.message("新版本已下载并验证。关闭当前聆译后将自动打开新版本。", 0x40)

    def launch_pending(self) -> None:
        if self.pending is None:
            return
        old = self.app_dir / "_internal"
        new = self.pending / "_internal"
        try:
            for relative in ("config", "models/voices"):
                source = old / relative
                if source.is_dir():
                    shutil.copytree(
                        source, new / relative, dirs_exist_ok=True,
                        ignore=shutil.ignore_patterns("webview"),
                    )
            executable = self.pending / "LingYi.exe"
            environment = {**os.environ, "PYINSTALLER_RESET_ENVIRONMENT": "1"}
            subprocess.Popen([str(executable)], cwd=self.pending, env=environment)
        except OSError as error:
            self.message(f"启动新版本或迁移数据失败。\n{error}", 0x30)
