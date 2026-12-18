"""Release readiness checks for the stage 5 packaging and driver evaluation."""

from __future__ import annotations

import ctypes
import importlib.util
import platform
import shutil
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Iterable

from audio.devices import enumerate_devices
from app.release_licenses import collect_licenses
from pipeline.voices import is_backend_installed
from virtual_audio.routing import find_matching_input, is_virtual_device


REQUIRED_MODULES = (
    "pyaudiowpatch",
    "faster_whisper",
    "argostranslate",
    "requests",
    "capture_system_or_process_audio",
    "sherpa_onnx",
)


@dataclass(frozen=True)
class CheckResult:
    name: str
    status: str
    detail: str


def _result(name: str, status: str, detail: str) -> CheckResult:
    if status not in {"ok", "warn", "error"}:
        raise ValueError(f"未知检查状态: {status}")
    return CheckResult(name=name, status=status, detail=detail)


def check_windows(
    platform_name: str | None = None,
    version: str | None = None,
    machine: str | None = None,
) -> CheckResult:
    platform_name = platform_name or sys.platform
    version = version or platform.version()
    machine = machine or platform.machine()
    if platform_name not in {"win32", "Windows"}:
        return _result("Windows 版本", "error", f"当前平台为 {platform_name}，目标平台是 Windows 10/11")
    parts = version.split(".")
    try:
        build = int(parts[2]) if len(parts) >= 3 else 0
    except ValueError:
        build = 0
    label = "Windows 11" if build >= 22000 else "Windows 10"
    detail = f"{label} (build {build or '未知'}, {machine})"
    if build and build < 19041:
        return _result("Windows 版本", "error", f"{detail}，低于支持的 build 19041")
    if machine.lower() not in {"amd64", "x86_64", "arm64"}:
        return _result("Windows 版本", "warn", f"{detail}，非 64 位架构未验证")
    return _result("Windows 版本", "ok", detail)


def check_python(
    version_info: Any | None = None,
    maxsize: int | None = None,
) -> CheckResult:
    version = version_info or sys.version_info
    bits = 64 if (maxsize if maxsize is not None else sys.maxsize) > 2**32 else 32
    detail = f"Python {version.major}.{version.minor}.{version.micro} ({bits} 位)"
    if bits != 64:
        return _result("Python 运行环境", "error", f"{detail}，需要 64 位 Python")
    if (version.major, version.minor) < (3, 11):
        return _result("Python 运行环境", "warn", f"{detail}，建议使用 Python 3.14")
    return _result("Python 运行环境", "ok", detail)


def check_dependencies(
    module_exists: Callable[[str], bool] | None = None,
) -> CheckResult:
    exists = module_exists or (
        lambda name: importlib.util.find_spec(name) is not None
    )
    missing = [name for name in REQUIRED_MODULES if not exists(name)]
    if missing:
        return _result(
            "运行依赖",
            "error",
            "缺少 Python 依赖: " + ", ".join(missing),
        )
    return _result("运行依赖", "ok", f"{len(REQUIRED_MODULES)} 项核心依赖均可用")


def check_disk_space(
    project_root: Path,
    *,
    min_free_gb: float = 5.0,
    disk_usage: Callable[[Path], Any] | None = None,
) -> CheckResult:
    usage = disk_usage or shutil.disk_usage
    try:
        state = usage(project_root)
        free_gb = state.free / (1024**3)
    except OSError as exc:
        return _result("磁盘空间", "warn", f"无法读取磁盘空间: {exc}")
    detail = f"可用 {free_gb:.1f} GB（要求至少 {min_free_gb:.1f} GB）"
    return _result("磁盘空间", "ok" if free_gb >= min_free_gb else "error", detail)


def check_models(project_root: Path) -> list[CheckResult]:
    results: list[CheckResult] = []
    whisper_dir = project_root / "models" / "whisper"
    whisper_ready = any(
        whisper_dir.glob(
            "models--Systran--faster-whisper-small/snapshots/*/model.bin"
        )
    )
    results.append(
        _result(
            "模型 · Whisper",
            "ok" if whisper_ready else "error",
            "faster-whisper small 已就绪"
            if whisper_ready
            else "未找到本地 Whisper small 模型，请运行 prepare-whisper",
        )
    )

    argos_dir = project_root / "models" / "argos" / "argos-packages"
    en_zh = any(argos_dir.glob("translate-en_zh*/model/model.bin"))
    zh_en = any(argos_dir.glob("translate-zh_en*/model/model.bin"))
    results.append(
        _result(
            "模型 · Argos",
            "ok" if en_zh and zh_en else "error",
            "中英双向离线语言包均已就绪"
            if en_zh and zh_en
            else "缺少 Argos 语言包，请运行 prepare-translation",
        )
    )

    voice_dir = project_root / "models" / "kokoro-v1_1"
    kokoro_ready = is_backend_installed(voice_dir)
    results.append(
        _result(
            "模型 · Kokoro 音色",
            "ok" if kokoro_ready else "warn",
            "基础本地神经音色已就绪"
            if kokoro_ready
            else "缺少 Kokoro 模型，可先回退系统语音，或运行 prepare-voices",
        )
    )
    return results


def check_gpu(
    *,
    which: Callable[[str], str | None] = shutil.which,
    run: Callable[..., Any] = subprocess.run,
) -> CheckResult:
    executable = which("nvidia-smi")
    if not executable:
        return _result("GPU / CUDA", "warn", "未检测到 NVIDIA GPU，将使用 CPU INT8")
    try:
        process = run(
            [
                executable,
                "--query-gpu=name,memory.total",
                "--format=csv,noheader",
            ],
            capture_output=True,
            text=True,
            timeout=3,
            check=False,
        )
        line = (process.stdout or "").strip().splitlines()
        gpu_name = line[0].strip() if line else "NVIDIA GPU"
    except Exception as exc:
        return _result("GPU / CUDA", "warn", f"无法读取 GPU 信息: {exc}")
    nvidia_root = Path(sys.prefix) / "Lib" / "site-packages" / "nvidia"
    cuda_ready = (
        (nvidia_root / "cublas" / "bin" / "cublas64_12.dll").is_file()
        and (nvidia_root / "cudnn" / "bin" / "cudnn64_9.dll").is_file()
    )
    if cuda_ready:
        return _result("GPU / CUDA", "ok", f"{gpu_name} · CUDA 运行库可用")
    return _result(
        "GPU / CUDA",
        "warn",
        f"{gpu_name} · 缺少可选 CUDA 运行库，将回退 CPU INT8",
    )


def _resolve_devices(devices: Iterable[Any] | None) -> tuple[list[Any], str | None]:
    if devices is not None:
        return list(devices), None
    try:
        import pyaudiowpatch as pyaudio

        with pyaudio.PyAudio() as audio:
            return list(enumerate_devices(audio)), None
    except Exception as exc:
        return [], str(exc)


def check_audio_devices(
    devices: Iterable[Any] | None = None,
    error: str | None = None,
) -> CheckResult:
    if devices is None:
        resolved, load_error = _resolve_devices(None)
    else:
        resolved, load_error = list(devices), error
    if load_error:
        return _result("音频设备", "error", f"无法枚举音频设备: {load_error}")
    outputs = [
        d for d in resolved if d.max_output_channels > 0 and not d.is_loopback
    ]
    inputs = [
        d for d in resolved if d.max_input_channels > 0 and not d.is_loopback
    ]
    if not outputs or not inputs:
        return _result(
            "音频设备",
            "error",
            f"输出设备 {len(outputs)} 个，输入设备 {len(inputs)} 个；需要同时存在输入和输出",
        )
    return _result(
        "音频设备",
        "ok",
        f"输出设备 {len(outputs)} 个，输入设备 {len(inputs)} 个",
    )


def check_virtual_audio(
    devices: Iterable[Any] | None = None,
    error: str | None = None,
) -> CheckResult:
    if devices is None:
        resolved, load_error = _resolve_devices(None)
    else:
        resolved, load_error = list(devices), error
    if load_error:
        return _result("虚拟音频端点", "warn", f"无法枚举虚拟音频端点: {load_error}")
    outputs = [
        d
        for d in resolved
        if d.max_output_channels > 0
        and not d.is_loopback
        and is_virtual_device(d.name)
    ]
    if not outputs:
        return _result(
            "虚拟音频端点",
            "warn",
            "未检测到虚拟音频设备；阶段 4 我方播报需要现有虚拟音频驱动，阶段 5 驱动签名仍待完成",
        )
    for output in outputs:
        matched = find_matching_input(output, resolved)
        if matched is not None:
            return _result(
                "虚拟音频端点",
                "ok",
                f"{output.name} → {matched.name}",
            )
    return _result(
        "虚拟音频端点",
        "warn",
        f"检测到虚拟输出端 {outputs[0].name}，但未匹配到对应输入麦克风",
    )


def check_signing_tools(
    which: Callable[[str], str | None] = shutil.which,
) -> CheckResult:
    signtool = which("signtool.exe") or which("signtool")
    if signtool:
        return _result("代码签名工具", "ok", f"已找到 signtool: {signtool}")
    return _result(
        "代码签名工具",
        "warn",
        "未找到 signtool.exe；生产驱动和安装包签名仍被证书与签名账号阻塞",
    )


def check_packaging_tools(
    module_exists: Callable[[str], bool] | None = None,
) -> CheckResult:
    exists = module_exists or (
        lambda name: importlib.util.find_spec(name) is not None
    )
    installed = [name for name in ("PyInstaller", "nuitka") if exists(name)]
    if installed:
        return _result("打包工具", "ok", f"已安装: {', '.join(installed)}")
    return _result(
        "打包工具",
        "warn",
        "未检测到 PyInstaller 或 Nuitka，尚未生成可分发安装包",
    )


def check_licenses(project_root: Path) -> CheckResult:
    name = "第三方许可证清单"
    try:
        packages, files = collect_licenses(project_root / "THIRD_PARTY_NOTICES.md")
    except (OSError, IndexError, ValueError) as error:
        return _result(name, "error", str(error))
    issues = []
    if packages:
        issues.append("未安装：" + "、".join(packages))
    if files:
        issues.append("缺许可证原文：" + "、".join(files))
    if issues:
        return _result(name, "error", "；".join(issues))
    return _result(name, "ok", "清单内 Python 组件均找到许可证文件")


def check_ffmpeg_licenses() -> CheckResult:
    name = "FFmpeg 分发许可"
    try:
        import av

        vendor = Path(av.__file__).resolve().parent.parent / "av.libs"
        codec = next(vendor.glob("avcodec-*.dll"))
        get_configuration = ctypes.CDLL(str(codec)).avcodec_configuration
        get_configuration.restype = ctypes.c_char_p
        configuration = get_configuration().decode("ascii").split()
    except (ImportError, AttributeError, OSError, StopIteration, UnicodeError) as error:
        return _result(name, "error", f"无法核验 FFmpeg 构建配置：{error}")
    flags = {"--enable-gpl", "--enable-nonfree", "--enable-libx264", "--enable-libx265"}
    enabled = sorted(flags.intersection(configuration))
    if enabled:
        return _result(name, "error", "需核定再分发许可及对应源码：" + " ".join(enabled))
    return _result(name, "ok", "未发现本检查所列的 GPL 或 nonfree 构建标记")


def collect_release_checks(
    project_root: Path,
    *,
    devices: Iterable[Any] | None = None,
    module_exists: Callable[[str], bool] | None = None,
    which: Callable[[str], str | None] = shutil.which,
    run: Callable[..., Any] = subprocess.run,
) -> list[CheckResult]:
    resolved_devices, device_error = _resolve_devices(devices)
    results = [
        check_windows(),
        check_python(),
        check_dependencies(module_exists),
        check_disk_space(project_root),
        *check_models(project_root),
        check_gpu(which=which, run=run),
        check_audio_devices(resolved_devices, device_error),
        check_virtual_audio(resolved_devices, device_error),
        check_signing_tools(which),
        check_packaging_tools(module_exists),
        check_licenses(project_root),
        check_ffmpeg_licenses(),
    ]
    return results


def run_release_check(
    project_root: Path,
    *,
    output: Callable[[str], None] = print,
) -> int:
    results = collect_release_checks(project_root)
    labels = {"ok": "OK", "warn": "WARN", "error": "ERROR"}
    for result in results:
        output(f"[{labels[result.status]:5}] {result.name}: {result.detail}")
    ok_count = sum(result.status == "ok" for result in results)
    warn_count = sum(result.status == "warn" for result in results)
    error_count = sum(result.status == "error" for result in results)
    output(
        f"汇总: 通过 {ok_count} / 警告 {warn_count} / 错误 {error_count}"
    )
    return 0 if error_count == 0 else 1
