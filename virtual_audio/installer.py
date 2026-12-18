"""Launch the optional, unmodified VB-CABLE installer from the local bundle."""

from __future__ import annotations

import hashlib
import io
import os
import subprocess
import tempfile
import zipfile
from pathlib import Path


PACKAGE_NAME = "VBCABLE_Driver_Pack46.zip"
PACKAGE_SHA256 = "bc44e8974191a5a2427d6c979e2dab08dbb09925f3f435dfa2f0ba3e45b6eb90"


def run_vb_cable_setup(package: Path) -> None:
    try:
        contents = package.read_bytes()
    except FileNotFoundError as exc:
        raise RuntimeError("找不到随附的 VB-CABLE 安装包，请使用官方下载安装。") from exc
    if hashlib.sha256(contents).hexdigest() != PACKAGE_SHA256:
        raise RuntimeError("VB-CABLE 安装包校验失败，请使用官方下载安装。")

    system_root = Path(os.environ.get("SystemRoot", r"C:\Windows"))
    powershell = system_root / "System32" / "WindowsPowerShell" / "v1.0" / "powershell.exe"
    with tempfile.TemporaryDirectory(prefix="lingyi-vb-cable-", ignore_cleanup_errors=True) as directory:
        with zipfile.ZipFile(io.BytesIO(contents)) as archive:
            archive.extractall(directory)
        setup = Path(directory) / "VBCABLE_Setup_x64.exe"
        result = subprocess.run(
            [
                str(powershell), "-NoProfile", "-NonInteractive", "-Command",
                "$ErrorActionPreference = 'Stop'\n"
                "try {\n"
                "  $setup = Start-Process -FilePath $env:LINGYI_VB_CABLE_SETUP "
                "-WorkingDirectory (Split-Path -LiteralPath $env:LINGYI_VB_CABLE_SETUP) "
                "-Verb RunAs -PassThru -Wait\n"
                "  if ($setup.ExitCode -ne 0) { exit 1 }\n"
                "} catch {\n"
                "  if ($_.Exception.NativeErrorCode -eq 1223) { exit 2 }\n"
                "  exit 1\n"
                "}",
            ],
            env={**os.environ, "LINGYI_VB_CABLE_SETUP": str(setup)},
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            creationflags=subprocess.CREATE_NO_WINDOW,
            check=False,
        )
        if result.returncode == 2:
            raise RuntimeError("已取消 VB-CABLE 的管理员授权。")
        if result.returncode:
            raise RuntimeError("VB-CABLE 安装未完成，请重试或使用官方下载安装。")
