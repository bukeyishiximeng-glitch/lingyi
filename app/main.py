"""Phase 0 command-line entry point."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path
from typing import Any

from audio.devices import enumerate_devices, format_device
from audio.recording import play_wav, record_wav
from audio.sources import (
    APPLICATION_KIND,
    SYSTEM_KIND,
    build_capture_target,
    discover_sources,
    format_source,
    record_source_wav,
)
from app.demo import run_demo
from pipeline.asr import prepare_whisper_model, transcribe_file
from pipeline.mt import (
    SUPPORTED_LANGUAGES,
    missing_argos_pairs,
    prepare_translation_packages,
    provider_from_environment,
    required_argos_pairs,
    warm_argos_translations,
)


PROJECT_ROOT = Path(__file__).resolve().parents[1]
DEFAULT_RECORDING = PROJECT_ROOT / "recordings" / "stage0-test.wav"
MODEL_ROOT = PROJECT_ROOT / "models"
LANGUAGE_CHOICES = tuple(SUPPORTED_LANGUAGES.values())
SOURCE_LANGUAGE_CHOICES = ("auto", *LANGUAGE_CHOICES)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="聆译 - 游戏实时语音翻译")
    commands = parser.add_subparsers(dest="command", required=True)

    commands.add_parser("list-devices", help="列出输入、输出和 WASAPI loopback 设备")

    record = commands.add_parser("record", help="录制一段 WAV 音频")
    record.add_argument("--source", choices=("loopback", "microphone"), default="loopback")
    record.add_argument("--device-index", type=int, help="使用 list-devices 输出中的设备编号")
    record.add_argument("--duration", type=float, default=30.0, help="录音时长，默认 30 秒")
    record.add_argument("--output", type=Path, default=DEFAULT_RECORDING)

    play = commands.add_parser("play", help="播放阶段 0 录音文件")
    play.add_argument("input", type=Path, nargs="?", default=DEFAULT_RECORDING)
    play.add_argument("--device-index", type=int, help="输出设备编号；省略时使用系统默认输出")

    commands.add_parser("list-sources", help="列出全部声音和正在发声的软件")

    record_source = commands.add_parser("record-source", help="从全部声音或指定软件录制 WAV")
    record_source.add_argument("--source", choices=(SYSTEM_KIND, APPLICATION_KIND), default=SYSTEM_KIND)
    record_source.add_argument("--pid", type=int, help="软件进程 ID，仅在 --source application 时使用")
    record_source.add_argument("--name", help="软件名称，仅在 --source application 且无 --pid 时使用")
    record_source.add_argument("--duration", type=float, default=30.0)
    record_source.add_argument("--output", type=Path, default=PROJECT_ROOT / "recordings" / "source-test.wav")
    record_source.add_argument("--sample-rate", type=int, default=16000)

    demo = commands.add_parser("demo", help="端到端演示：音频 -> 识别 -> 翻译 -> 字幕")
    demo.add_argument("input", type=Path, nargs="?", default=PROJECT_ROOT / "tests" / "fixtures" / "jfk.wav")
    demo.add_argument("--capture", choices=(SYSTEM_KIND, APPLICATION_KIND), help="实时采集；省略则使用 input 文件")
    demo.add_argument("--pid", type=int)
    demo.add_argument("--name")
    demo.add_argument("--duration", type=float, default=5.0)
    demo.add_argument("--output", type=Path, default=PROJECT_ROOT / "recordings" / "demo-capture.wav")
    demo.add_argument("--model-name", default="small")
    demo.add_argument("--model-dir", type=Path, default=MODEL_ROOT / "whisper")
    demo.add_argument("--source-language", choices=SOURCE_LANGUAGE_CHOICES, default="auto")
    demo.add_argument("--target-language", choices=LANGUAGE_CHOICES, default="zh")
    demo.add_argument("--translation-dir", type=Path, default=MODEL_ROOT / "argos")
    demo.add_argument("--translator", choices=("argos", "baidu", "volc"), default="argos")
    demo.add_argument("--fallback-offline", action="store_true")
    demo.add_argument("--device", choices=("cpu", "cuda"), default="cpu")
    demo.add_argument("--compute-type", default="int8")
    demo.add_argument("--no-window", action="store_true")
    demo.add_argument("--overlay-seconds", type=float, default=8.0)

    live = commands.add_parser("live", help="实时翻译：采集声音并输出字幕")
    live.add_argument("--source", choices=(SYSTEM_KIND, APPLICATION_KIND), default=SYSTEM_KIND)
    live.add_argument("--pid", type=int)
    live.add_argument("--name")
    live.add_argument("--input", type=Path, help="用 WAV 模拟实时输入（测试用）")
    live.add_argument("--duration", type=float, default=0.0, help="运行秒数，0 表示直到 Ctrl+C")
    live.add_argument("--model-name", default="small")
    live.add_argument("--model-dir", type=Path, default=MODEL_ROOT / "whisper")
    live.add_argument("--source-language", choices=SOURCE_LANGUAGE_CHOICES, default="auto")
    live.add_argument("--target-language", choices=LANGUAGE_CHOICES, default="zh")
    live.add_argument("--translation-dir", type=Path, default=MODEL_ROOT / "argos")
    live.add_argument("--translator", choices=("argos", "baidu", "volc"), default="argos")
    live.add_argument("--fallback-offline", action="store_true")
    live.add_argument("--device", choices=("cpu", "cuda"), default="cpu")
    live.add_argument("--compute-type", default="int8")
    live.add_argument("--max-queue", type=int, default=2)

    gui = commands.add_parser("gui", help="打开桌面界面")
    gui.add_argument("--auto-close", type=float, default=0.0, help="自动关闭秒数（测试用）")

    commands.add_parser(
        "release-check",
        help="阶段 5 发布前检查：环境、模型、音频端点和签名/打包工具",
    )

    prepare_whisper = commands.add_parser("prepare-whisper", help="显式下载 Whisper 模型到本地")
    prepare_whisper.add_argument("--model-name", default="small")
    prepare_whisper.add_argument("--model-dir", type=Path, default=MODEL_ROOT / "whisper")
    prepare_whisper.add_argument("--device", choices=("cpu", "cuda"), default="cpu")
    prepare_whisper.add_argument("--compute-type", default="int8")

    prepare_translation = commands.add_parser(
        "prepare-translation", help="显式下载 Argos 离线语言包到本地"
    )
    prepare_translation.add_argument("--model-dir", type=Path, default=MODEL_ROOT / "argos")
    prepare_translation.add_argument(
        "--pairs",
        default="en-zh,zh-en",
        help="按需下载的语言对（逗号分隔，如 en-zh,zh-en 或 ja-zh,zh-ja，非英语言对自动展开英语中转包）",
    )

    prepare_voices = commands.add_parser(
        "prepare-voices", help="显式下载 Kokoro 中英文本地音色模型"
    )
    prepare_voices.add_argument(
        "--voice-dir", type=Path, default=MODEL_ROOT / "kokoro-v1_1"
    )

    transcribe = commands.add_parser("transcribe", help="离线识别固定音频并可选翻译")
    transcribe.add_argument("input", type=Path)
    transcribe.add_argument("--model-name", default="small")
    transcribe.add_argument("--model-dir", type=Path, default=MODEL_ROOT / "whisper")
    transcribe.add_argument("--source-language", choices=SOURCE_LANGUAGE_CHOICES, default="auto")
    transcribe.add_argument("--target-language", choices=LANGUAGE_CHOICES)
    transcribe.add_argument("--translation-dir", type=Path, default=MODEL_ROOT / "argos")
    transcribe.add_argument("--translator", choices=("argos", "baidu", "volc"), default="argos")
    transcribe.add_argument("--fallback-offline", action="store_true")
    transcribe.add_argument("--device", choices=("cpu", "cuda"), default="cpu")
    transcribe.add_argument("--compute-type", default="int8")
    return parser


def load_audio_module() -> Any:
    try:
        import pyaudiowpatch as pyaudio
    except ImportError as exc:
        raise RuntimeError("缺少 PyAudioWPatch，请先运行 scripts\\setup.ps1") from exc
    return pyaudio


def resolve_recording_device(audio: Any, source: str, device_index: int | None) -> dict[str, Any]:
    if device_index is not None:
        return audio.get_device_info_by_index(device_index)
    if source == "loopback":
        return audio.get_default_wasapi_loopback()
    return audio.get_default_input_device_info()


def run_list_devices(pyaudio: Any) -> int:
    with pyaudio.PyAudio() as audio:
        print("idx | direction        |   rate | host         | loopback | name")
        print("----+------------------+--------+--------------+----------+----------------")
        for device in enumerate_devices(audio):
            print(format_device(device))
    return 0


def run_record(pyaudio: Any, args: argparse.Namespace) -> int:
    with pyaudio.PyAudio() as audio:
        device = resolve_recording_device(audio, args.source, args.device_index)
        recording_format = record_wav(
            pyaudio,
            audio,
            device,
            args.duration,
            args.output,
        )
    print(
        f"录音完成: {args.output} "
        f"({recording_format.sample_rate} Hz, {recording_format.channels} 声道)"
    )
    return 0


def run_play(pyaudio: Any, args: argparse.Namespace) -> int:
    if not args.input.is_file():
        raise FileNotFoundError(f"找不到 WAV 文件: {args.input}")
    with pyaudio.PyAudio() as audio:
        play_wav(pyaudio, audio, args.input, args.device_index)
    print(f"播放完成: {args.input}")
    return 0


def run_list_sources() -> int:
    print("类型 | 状态 |    PID | 可执行文件 | 名称")
    for source in discover_sources():
        print(format_source(source))
    return 0


def run_record_source(args: argparse.Namespace) -> int:
    target = build_capture_target(args.source, args.pid, args.name)
    record_source_wav(target, args.duration, args.output, args.sample_rate)
    print(f"录音完成: {args.output} ({args.sample_rate} Hz, 1 声道)")
    return 0


def run_prepare_whisper(args: argparse.Namespace) -> int:
    print(f"准备 Whisper 模型: {args.model_name}")
    prepare_whisper_model(args.model_name, args.model_dir, args.device, args.compute_type)
    print(f"Whisper 模型已就绪: {args.model_dir}")
    return 0


def _parse_raw_translation_pairs(raw: str) -> tuple[tuple[str, str], ...]:
    pairs: list[tuple[str, str]] = []
    for item in (raw or "").split(","):
        token = item.strip()
        if not token:
            continue
        normalized = token.replace("->", "-")
        parts = [part.strip().lower() for part in normalized.split("-") if part.strip()]
        if len(parts) != 2:
            raise ValueError(f"无效的语言对格式: {token}（示例: ja-zh,zh-ja）")
        pair = (parts[0], parts[1])
        if pair[0] != pair[1] and pair not in pairs:
            pairs.append(pair)
    if not pairs:
        raise ValueError("未指定需要下载的有效语言对")
    return tuple(pairs)


def _parse_translation_pairs(raw: str) -> tuple[tuple[str, str], ...]:
    expanded: list[tuple[str, str]] = []
    for from_code, to_code in _parse_raw_translation_pairs(raw):
        for pair in required_argos_pairs(from_code, to_code):
            if pair not in expanded:
                expanded.append(pair)
    if not expanded:
        raise ValueError("未指定需要下载的有效语言对")
    return tuple(expanded)


def run_prepare_translation(args: argparse.Namespace) -> int:
    raw_pairs = _parse_raw_translation_pairs(getattr(args, "pairs", "en-zh,zh-en"))
    missing = missing_argos_pairs(args.model_dir, raw_pairs)
    if not missing:
        print(f"Argos 语言包已就绪: {args.model_dir}")
        return 0
    pair_labels = ", ".join(f"{src}->{tgt}" for src, tgt in missing)
    print(f"准备 Argos 语言包: {pair_labels}")
    prepare_translation_packages(args.model_dir, raw_pairs)
    print(f"Argos 语言包已就绪: {args.model_dir}")
    return 0


def run_prepare_voices(args: argparse.Namespace) -> int:
    from pipeline.voices import prepare_voices

    print("准备 Kokoro 本地神经音色模型")
    prepare_voices(args.voice_dir, progress=print)
    print(f"Kokoro 音色已就绪: {args.voice_dir}")
    return 0


def run_transcribe(args: argparse.Namespace) -> int:
    source_language = None if args.source_language == "auto" else args.source_language
    print("状态: ASR 开始")
    result = transcribe_file(
        args.input,
        args.model_name,
        args.model_dir,
        source_language,
        args.device,
        args.compute_type,
    )
    print(f"状态: ASR 完成，语言={result.language}，置信度={result.language_probability:.3f}")
    if not result.segments:
        print("结果: 未检测到有效语音")
        return 0

    source_code = source_language or result.language
    provider = None
    if args.target_language:
        provider = provider_from_environment(args.translator, args.translation_dir, args.fallback_offline)
    for index, segment in enumerate(result.segments, start=1):
        print(f"[{index}] {segment.start:.2f}-{segment.end:.2f}s 原文: {segment.text}")
        if args.target_language:
            translated = provider.translate(segment.text, source_code, args.target_language)
            print(f"    翻译: {translated}")
    return 0


def run_live(args: argparse.Namespace) -> int:
    from faster_whisper.audio import decode_audio

    from pipeline.realtime import RealtimeEngine, load_local_whisper_model

    source_language = None if args.source_language == "auto" else args.source_language
    model = load_local_whisper_model(args.model_name, args.model_dir, args.device, args.compute_type)
    provider = provider_from_environment(args.translator, args.translation_dir, args.fallback_offline)
    if args.translator == "argos":
        warm_from = source_language or ("zh" if args.target_language == "en" else "en")
        print("状态: 预热离线翻译模型...")
        warm_argos_translations(args.translation_dir, ((warm_from, args.target_language),))

    def on_subtitle(event: Any) -> None:
        print(f"[{event.session_time:5.1f}s] {event.original}")
        print(
            f"          -> {event.translated}  "
            f"(ASR {event.asr_seconds:.2f}s, MT {event.translate_seconds:.2f}s)"
        )
        sys.stdout.flush()

    engine = RealtimeEngine(
        model=model,
        provider=provider,
        source_language=source_language,
        target_language=args.target_language,
        max_queue=args.max_queue,
        on_subtitle=on_subtitle,
        on_status=lambda message: print(f"状态: {message}"),
    )
    if args.input:
        import time

        print(f"状态: 使用 WAV 模拟实时输入: {args.input}")
        audio = decode_audio(str(args.input), sampling_rate=16000)
        data = audio.astype("float32").tobytes()
        chunk_bytes = 1600 * 4

        def paced_chunks() -> Any:
            for index in range(0, len(data), chunk_bytes):
                chunk = data[index : index + chunk_bytes]
                yield chunk
                time.sleep(len(chunk) / 4 / 16000)

        engine.run_chunks(paced_chunks())
    else:
        target = build_capture_target(args.source, args.pid, args.name)
        print("状态: 实时监听中，按 Ctrl+C 停止")
        duration = args.duration if args.duration > 0 else None
        try:
            engine.run_stream(target, duration=duration)
        except KeyboardInterrupt:
            engine.stop()
    print(f"状态: 已停止，丢弃队列片段={engine.queue.dropped}")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        if args.command == "list-devices":
            pyaudio = load_audio_module()
            return run_list_devices(pyaudio)
        if args.command == "record":
            pyaudio = load_audio_module()
            return run_record(pyaudio, args)
        if args.command == "play":
            pyaudio = load_audio_module()
            return run_play(pyaudio, args)
        if args.command == "list-sources":
            return run_list_sources()
        if args.command == "record-source":
            return run_record_source(args)
        if args.command == "demo":
            return run_demo(args)
        if args.command == "live":
            return run_live(args)
        if args.command == "gui":
            from app.web_runtime import run_web_gui

            return run_web_gui(args.auto_close)
        if args.command == "release-check":
            from app.release_check import run_release_check

            return run_release_check(PROJECT_ROOT)
        if args.command == "prepare-whisper":
            return run_prepare_whisper(args)
        if args.command == "prepare-translation":
            return run_prepare_translation(args)
        if args.command == "prepare-voices":
            return run_prepare_voices(args)
        if args.command == "transcribe":
            return run_transcribe(args)
    except Exception as exc:
        print(f"音频操作失败: {exc}", file=sys.stderr)
        return 1
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
