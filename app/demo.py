"""One-shot demo: audio -> ASR -> translation -> console + subtitle overlay."""

from __future__ import annotations

import argparse
from dataclasses import dataclass
from pathlib import Path

from audio.sources import (
    APPLICATION_KIND,
    SYSTEM_KIND,
    build_capture_target,
    record_source_wav,
)
from pipeline.asr import transcribe_file
from pipeline.mt import provider_from_environment


@dataclass(frozen=True)
class DemoLine:
    start: float
    end: float
    original: str
    translated: str


def acquire_audio(args: argparse.Namespace) -> tuple[Path, str]:
    """Return a local WAV and a human-readable source label."""

    if args.capture == SYSTEM_KIND:
        target = build_capture_target(SYSTEM_KIND, None, None)
        record_source_wav(target, args.duration, args.output)
        return args.output, "系统全部声音"
    if args.capture == APPLICATION_KIND:
        target = build_capture_target(APPLICATION_KIND, args.pid, args.name)
        record_source_wav(target, args.duration, args.output)
        return args.output, f"指定软件 pid={args.pid or args.name}"
    return args.input, str(args.input)


def build_demo_lines(
    args: argparse.Namespace,
    audio_path: Path,
) -> tuple[list[DemoLine], str, float]:
    """Run ASR and translation, returning subtitle lines and language info."""

    source_language = None if args.source_language == "auto" else args.source_language
    result = transcribe_file(
        audio_path,
        args.model_name,
        args.model_dir,
        source_language,
        args.device,
        args.compute_type,
    )
    source_code = source_language or result.language
    provider = None
    if args.target_language:
        provider = provider_from_environment(
            args.translator,
            args.translation_dir,
            args.fallback_offline,
        )
    lines: list[DemoLine] = []
    for segment in result.segments:
        translated = ""
        if provider is not None:
            translated = provider.translate(segment.text, source_code, args.target_language)
        lines.append(DemoLine(segment.start, segment.end, segment.text, translated))
    return lines, result.language, result.language_probability


def show_subtitle_overlay(lines: list[DemoLine], seconds: float) -> None:
    """Show the latest line in a frameless topmost translucent window."""

    if not lines:
        return
    import tkinter as tk

    latest = lines[-1]
    root = tk.Tk()
    root.overrideredirect(True)
    root.attributes("-topmost", True)
    try:
        root.attributes("-alpha", 0.86)
    except tk.TclError:
        pass
    root.configure(bg="#111111")

    screen_w = root.winfo_screenwidth()
    screen_h = root.winfo_screenheight()
    width = max(360, min(760, screen_w - 120))
    height = 150
    x = (screen_w - width) // 2
    y = screen_h - height - 90
    root.geometry(f"{width}x{height}+{x}+{y}")

    text = latest.translated or latest.original
    main_label = tk.Label(
        root,
        text=text,
        bg="#111111",
        fg="#ffffff",
        font=("Microsoft YaHei UI", 18, "bold"),
        wraplength=width - 48,
        justify="center",
    )
    main_label.pack(expand=True)
    if latest.translated:
        original_label = tk.Label(
            root,
            text=latest.original,
            bg="#111111",
            fg="#bbbbbb",
            font=("Microsoft YaHei UI", 11),
            wraplength=width - 48,
            justify="center",
        )
        original_label.pack(side="bottom", pady=(0, 12))

    root.bind("<Escape>", lambda _event: root.destroy())
    root.after(int(seconds * 1000), root.destroy)
    root.mainloop()


def run_demo(args: argparse.Namespace) -> int:
    audio_path, source_label = acquire_audio(args)
    print(f"状态: 音频来源 = {source_label}")
    print("状态: ASR 开始")
    lines, language, probability = build_demo_lines(args, audio_path)
    print(f"状态: ASR 完成，语言={language}，置信度={probability:.3f}")
    if not lines:
        print("结果: 未检测到有效语音，未生成字幕")
        return 0

    for index, line in enumerate(lines, start=1):
        print(f"[{index}] {line.start:.2f}-{line.end:.2f}s 原文: {line.original}")
        if line.translated:
            print(f"    译文: {line.translated}")

    if args.no_window:
        print("结果: 未显示字幕窗口（--no-window）")
    else:
        print(f"结果: 字幕窗口已显示，{args.overlay_seconds:.0f} 秒后自动关闭")
        show_subtitle_overlay(lines, args.overlay_seconds)
    return 0
