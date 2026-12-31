"""Desktop UI shell for stage 2 real-time translation (tkinter)."""

from __future__ import annotations

import base64
import math
import os
import queue
import sys
import threading
import time
import tkinter as tk
import uuid
import webbrowser
from datetime import datetime
from pathlib import Path
from tkinter import filedialog
from tkinter import font as tkfont
from tkinter import ttk
from typing import Any, Callable

from audio.devices import enumerate_devices
from audio.sources import APPLICATION_KIND, SYSTEM_KIND, discover_sources
from app.hotkeys import detect_pressed_key, is_key_down, key_display_name
from app.settings_store import AppSettingsStore
from overlay.window import SubtitleOverlay
from pipeline.glossary import GlossaryProvider, GlossaryStore
from pipeline.history import HistoryStore
from pipeline.mt import LANGUAGE_NAMES as _MT_LANGUAGE_NAMES, SUPPORTED_LANGUAGES

PROJECT_ROOT = Path(__file__).resolve().parents[1]
MODEL_ROOT = PROJECT_ROOT / "models"
APP_NAME = "聆译"
APP_TAGLINE = "实时语音翻译"
APP_VERSION = "0.6.3"
APP_BG = "#f3f3f6"
SURFACE = "#ffffff"
SURFACE_SOFT = "#f7f7f9"
SURFACE_STRONG = "#eeeef2"
CARD_BORDER = "#e2e3e8"
CARD_RADIUS = 19
MUTED = "#5f6068"
ACCENT = "#0071ec"
ACCENT_TEXT = "#0062ce"
ACCENT_WASH = "#e8f2ff"
GREEN = "#177a43"
RED = "#c93642"
UI_FONT = "Microsoft YaHei UI"

LANGUAGES = dict(SUPPORTED_LANGUAGES)
LANGUAGE_NAMES = dict(_MT_LANGUAGE_NAMES)
TRANSLATORS = {
    "本地 Argos（离线）": "argos",
    "百度翻译（在线）": "baidu",
    "火山引擎（在线）": "volc",
}


def _mix_color(start: str, end: str, amount: float) -> str:
    amount = max(0.0, min(1.0, amount))
    try:
        start_rgb = tuple(int(start[i : i + 2], 16) for i in (1, 3, 5))
        end_rgb = tuple(int(end[i : i + 2], 16) for i in (1, 3, 5))
    except (ValueError, TypeError):
        return end
    return "#" + "".join(
        f"{round(a + (b - a) * amount):02x}" for a, b in zip(start_rgb, end_rgb)
    )


def _ease_out_cubic(value: float) -> float:
    return 1 - (1 - value) ** 3


def _ease_in_cubic(value: float) -> float:
    return value**3


def _rounded_points(x1: float, y1: float, x2: float, y2: float, radius: float) -> list[float]:
    radius = max(0.0, min(radius, (x2 - x1) / 2, (y2 - y1) / 2))
    return [
        x1 + radius, y1, x1 + radius, y1,
        x2 - radius, y1, x2 - radius, y1,
        x2, y1, x2, y1 + radius,
        x2, y1 + radius, x2, y2 - radius,
        x2, y2 - radius, x2, y2,
        x2 - radius, y2, x2 - radius, y2,
        x1 + radius, y2, x1 + radius, y2,
        x1, y2, x1, y2 - radius,
        x1, y2 - radius, x1, y1 + radius,
        x1, y1 + radius, x1, y1,
        x1 + radius, y1,
    ]


def _draw_rounded_polygon(
    canvas: tk.Canvas,
    x1: float,
    y1: float,
    x2: float,
    y2: float,
    radius: float,
    *,
    fill: str,
    outline: str = "",
    width: int = 0,
    tags: str | tuple[str, ...] = (),
) -> int:
    return canvas.create_polygon(
        _rounded_points(x1, y1, x2, y2, radius),
        smooth=True,
        splinesteps=24,
        fill=fill,
        outline=outline,
        width=width,
        tags=tags,
    )


class RoundedPanel(tk.Canvas):
    """A canvas-backed rounded surface whose content frame stays inside the shape."""

    def __init__(
        self,
        master: tk.Misc,
        *,
        background: str,
        fill: str,
        outline: str,
        radius: int = CARD_RADIUS,
        inset: int = 6,
        fixed_body_height: int | None = None,
        **kwargs: Any,
    ):
        super().__init__(master, bg=background, highlightthickness=0, bd=0, **kwargs)
        self._background = background
        self._fill = fill
        self._outline = outline
        self._radius = radius
        self._inset = inset
        self._fixed_body_height = fixed_body_height
        self._shape_id: int | None = None
        self._body_size: tuple[int, int] | None = None
        self.body = tk.Frame(self, bg=fill)
        self._body_id = self.create_window(inset, inset, anchor="nw", window=self.body)
        self.bind("<Configure>", self._redraw, add="+")

    def _redraw(self, _event: tk.Event | None = None) -> None:
        width = max(1, self.winfo_width())
        height = max(1, self.winfo_height())
        points = _rounded_points(
            0.75,
            0.75,
            width - 0.75,
            height - 0.75,
            min(self._radius, width / 2, height / 2),
        )
        if self._shape_id is None:
            self._shape_id = _draw_rounded_polygon(
                self,
                0.75,
                0.75,
                width - 0.75,
                height - 0.75,
                min(self._radius, width / 2, height / 2),
                fill=self._fill,
                outline=self._outline,
                width=1,
            )
            self.tag_lower(self._shape_id)
        else:
            self.coords(self._shape_id, *points)
        body_width = max(1, width - self._inset * 2)
        body_height = (
            max(1, self._fixed_body_height)
            if self._fixed_body_height is not None
            else max(1, height - self._inset * 2)
        )
        body_size = (body_width, body_height)
        if body_size != self._body_size:
            self._body_size = body_size
            self.itemconfigure(
                self._body_id,
                width=body_width,
                height=body_height,
            )

    def set_outline(self, color: str) -> None:
        self._outline = color
        if self._shape_id is not None:
            self.itemconfigure(self._shape_id, outline=color)


class RoundedButton(tk.Canvas):
    """Canvas button with interruptible hover and press feedback."""

    def __init__(
        self,
        master: tk.Misc,
        text: str,
        command: Callable[[], None],
        *,
        background: str,
        fill: str,
        hover_fill: str,
        pressed_fill: str,
        disabled_fill: str,
        foreground: str = "#ffffff",
        disabled_foreground: str = "#ffffff",
        radius: int = 12,
        height: int = 42,
        font: tuple[Any, ...] = ("Microsoft YaHei UI", 10, "bold"),
        state: str = "normal",
    ):
        super().__init__(
            master,
            height=height,
            bg=background,
            highlightthickness=0,
            bd=0,
            cursor="hand2",
        )
        self._command = command
        self._text = text
        self._fill = fill
        self._hover_fill = hover_fill
        self._pressed_fill = pressed_fill
        self._disabled_fill = disabled_fill
        self._foreground = foreground
        self._disabled_foreground = disabled_foreground
        self._current_fill = fill
        self._current_foreground = foreground
        self._radius = radius
        self._font = font
        self._state = state
        self._hovered = False
        self._pressed = False
        self._color_job: str | None = None
        if state == "disabled":
            self._current_fill = disabled_fill
            self._current_foreground = disabled_foreground
            self.configure(cursor="arrow")
        self.bind("<Configure>", lambda _event: self._draw(), add="+")
        self.bind("<Enter>", self._on_enter, add="+")
        self.bind("<Leave>", self._on_leave, add="+")
        self.bind("<ButtonPress-1>", self._on_press, add="+")
        self.bind("<ButtonRelease-1>", self._on_release, add="+")

    def configure(self, cnf: dict[str, Any] | None = None, **kwargs: Any) -> Any:
        text = kwargs.pop("text", None)
        state = kwargs.pop("state", None)
        if cnf is not None:
            cnf = dict(cnf)
            if "text" in cnf:
                text = cnf.pop("text")
            if "state" in cnf:
                state = cnf.pop("state")
        result = super().configure(cnf, **kwargs) if cnf or kwargs else None
        if text is not None:
            self._text = str(text)
            self._draw()
        if state is not None:
            self._set_state(str(state))
        return result

    config = configure

    def set_palette(
        self,
        *,
        fill: str,
        hover_fill: str,
        pressed_fill: str,
        foreground: str,
    ) -> None:
        self._fill = fill
        self._hover_fill = hover_fill
        self._pressed_fill = pressed_fill
        self._foreground = foreground
        self._current_fill = fill
        self._current_foreground = foreground
        self._draw()

    def _draw(self) -> None:
        width = max(2, self.winfo_width())
        height = max(2, self.winfo_height())
        offset = 1 if self._pressed and self._state == "normal" else 0
        self.delete("all")
        _draw_rounded_polygon(
            self,
            1,
            1 + offset,
            width - 1,
            height - 1 - offset,
            min(self._radius, (height - 2) / 2),
            fill=self._current_fill,
        )
        self.create_text(
            width / 2,
            height / 2 + offset,
            text=self._text,
            fill=self._current_foreground,
            font=self._font,
            anchor="center",
        )

    def _animate_colors(
        self,
        target_fill: str,
        target_foreground: str | None = None,
        duration_ms: int = 150,
    ) -> None:
        if self._color_job is not None:
            try:
                self.after_cancel(self._color_job)
            except tk.TclError:
                pass
            self._color_job = None
        start_fill = self._current_fill
        start_foreground = self._current_foreground
        end_foreground = target_foreground or self._current_foreground
        started_at = time.monotonic()

        def tick() -> None:
            progress = min(1.0, (time.monotonic() - started_at) * 1000 / max(1, duration_ms))
            eased = _ease_out_cubic(progress)
            self._current_fill = _mix_color(start_fill, target_fill, eased)
            self._current_foreground = _mix_color(start_foreground, end_foreground, eased)
            try:
                self._draw()
            except tk.TclError:
                self._color_job = None
                return
            if progress < 1:
                self._color_job = self.after(16, tick)
            else:
                self._current_fill = target_fill
                self._current_foreground = end_foreground
                self._color_job = None
                self._draw()

        tick()

    def _set_state(self, state: str) -> None:
        if state == self._state:
            return
        self._state = state
        if state == "disabled":
            self._hovered = False
            self._pressed = False
            self.configure(cursor="arrow")
            self._animate_colors(self._disabled_fill, self._disabled_foreground, 180)
        else:
            self.configure(cursor="hand2")
            target = self._hover_fill if self._hovered else self._fill
            self._animate_colors(target, self._foreground, 180)

    def _on_enter(self, _event: tk.Event) -> None:
        self._hovered = True
        if self._state == "normal" and not self._pressed:
            self._animate_colors(self._hover_fill, self._foreground, 140)

    def _on_leave(self, _event: tk.Event) -> None:
        self._hovered = False
        if self._state == "normal":
            self._pressed = False
            self._draw()
            self._animate_colors(self._fill, self._foreground, 180)

    def _on_press(self, _event: tk.Event) -> None:
        if self._state != "normal":
            return
        self._pressed = True
        self._draw()
        self._animate_colors(self._pressed_fill, self._foreground, 80)

    def _on_release(self, event: tk.Event) -> None:
        if self._state != "normal" or not self._pressed:
            return
        self._pressed = False
        inside = 0 <= event.x < self.winfo_width() and 0 <= event.y < self.winfo_height()
        target = self._hover_fill if inside else self._fill
        self._draw()
        self._animate_colors(target, self._foreground, 150)
        if inside:
            self._command()


class ToggleSwitch(tk.Canvas):
    """A compact switch bound to the same BooleanVar used by the app logic."""

    def __init__(
        self,
        master: tk.Misc,
        variable: tk.BooleanVar,
        *,
        background: str = SURFACE,
        command: Callable[[], None] | None = None,
    ):
        super().__init__(
            master,
            width=46,
            height=30,
            bg=background,
            highlightthickness=0,
            bd=0,
            cursor="hand2",
        )
        self.variable = variable
        self.command = command
        self._trace = variable.trace_add("write", lambda *_: self._draw())
        self.bind("<Button-1>", self._toggle)
        self.bind("<space>", self._toggle)
        self.bind("<Destroy>", self._remove_trace, add="+")
        self._draw()

    def _toggle(self, _event: tk.Event | None = None) -> str:
        self.variable.set(not self.variable.get())
        if self.command is not None:
            self.command()
        return "break"

    def _remove_trace(self, _event: tk.Event | None = None) -> None:
        try:
            self.variable.trace_remove("write", self._trace)
        except (tk.TclError, ValueError):
            pass

    def _draw(self) -> None:
        if not self.winfo_exists():
            return
        active = bool(self.variable.get())
        self.delete("all")
        self.create_oval(1, 3, 27, 29, fill=ACCENT if active else "#b8bac1", outline="")
        self.create_oval(19, 3, 45, 29, fill=ACCENT if active else "#b8bac1", outline="")
        self.create_rectangle(14, 3, 32, 29, fill=ACCENT if active else "#b8bac1", outline="")
        knob_left = 18 if active else 4
        self.create_oval(
            knob_left,
            5,
            knob_left + 20,
            25,
            fill="#ffffff",
            outline="#dfe1e6",
        )


def apply_windows_chrome(root: tk.Tk) -> None:
    """Match the native title bar to the light app design on Windows 11."""

    if sys.platform != "win32":
        return
    try:
        import ctypes
        from ctypes import wintypes

        root.update_idletasks()
        user32 = ctypes.windll.user32
        hwnd = user32.GetParent(root.winfo_id()) or root.winfo_id()
        dwmapi = ctypes.windll.dwmapi
        dwmapi.DwmSetWindowAttribute.argtypes = [
            wintypes.HWND,
            wintypes.DWORD,
            ctypes.c_void_p,
            wintypes.DWORD,
        ]
        dwmapi.DwmSetWindowAttribute.restype = ctypes.c_long

        def set_int(attribute: int, value: int) -> None:
            data = ctypes.c_int(value)
            dwmapi.DwmSetWindowAttribute(hwnd, attribute, ctypes.byref(data), ctypes.sizeof(data))

        def set_color(attribute: int, rgb: tuple[int, int, int]) -> None:
            r, g, b = rgb
            data = ctypes.c_uint(r | (g << 8) | (b << 16))
            dwmapi.DwmSetWindowAttribute(hwnd, attribute, ctypes.byref(data), ctypes.sizeof(data))

        set_int(20, 0)  # DWMWA_USE_IMMERSIVE_DARK_MODE = off
        set_int(33, 2)  # DWMWA_WINDOW_CORNER_PREFERENCE = round
        set_color(35, (255, 255, 255))  # DWMWA_CAPTION_COLOR
        set_color(36, (17, 24, 39))  # DWMWA_TEXT_COLOR
        set_color(34, (229, 231, 235))  # DWMWA_BORDER_COLOR
        # Round native Tk child windows, including the device picker and settings.
        def round_hwnd(widget: tk.Misc) -> None:
            try:
                child_hwnd = user32.GetParent(widget.winfo_id()) or widget.winfo_id()
                dwmapi.DwmSetWindowAttribute(
                    child_hwnd, 33, ctypes.byref(ctypes.c_int(2)), ctypes.sizeof(ctypes.c_int)
                )
            except Exception:
                pass

        root.after(250, lambda: [round_hwnd(widget) for widget in root.winfo_children() if isinstance(widget, tk.Toplevel)])
    except Exception:
        pass


class TranslatorApp:
    def __init__(
        self,
        root: tk.Tk,
        *,
        overlay_factory: Callable[[tk.Tk], Any] | None = None,
    ):
        self.root = root
        self.events: queue.Queue[tuple[str, Any]] = queue.Queue()
        self.engine: Any = None
        self.mic_engine: Any = None
        self.worker: threading.Thread | None = None
        self.mic_worker: threading.Thread | None = None
        self.running = False
        self.paused = False
        self.source_map: dict[str, tuple[str, int | None]] = {}
        self.mic_map: dict[str, int | None] = {}
        self.output_device_map: dict[str, int | None] = {"系统默认输出设备": None}
        self.virtual_output_map: dict[str, int | None] = {"未选择": None}
        self.virtual_input_map: dict[str, str] = {}
        self._voice_ids: dict[str, str | None] = {"unified": None}
        self._voice_label_maps: dict[str, dict[str, str]] = {}
        self._preview_stop = threading.Event()
        self._preview_thread: threading.Thread | None = None
        self._preview_synth: Any = None
        self._preview_token = 0
        self._voice_pack_downloading: str | None = None
        self._voice_importing = False
        self.voice_synthesizer: Any = None
        self.speech_service: Any = None
        self.self_speech_service: Any = None
        self._tts_enabled = threading.Event()
        self._ptt_mode = False
        self._ptt_key_down = False
        self._ptt_capturing = False
        self._stop_requested = False
        self._user32: Any = None
        self._poll_job: str | None = None
        self._tween_jobs: dict[Any, str] = {}
        self._listening_pulse_job: str | None = None
        self._header_text = "英语 ↔ 中文"
        self.ui_messages: list[dict[str, Any]] = []
        self._ui_message_serial = 0
        self._ui_status_serial = 0
        self.history_store = HistoryStore(PROJECT_ROOT / "config" / "history.json")
        # 初始化游戏战术术语库（构造时自动调用 load() 容错加载内置与用户词条）
        self.glossary_store = GlossaryStore(PROJECT_ROOT / "config" / "glossary.json")
        self._active_history: dict[str, Any] | None = None
        self._whisper_model: Any = None
        self._whisper_model_lock = threading.Lock()
        self._warmup_started = False
        self.user_settings_store = AppSettingsStore(
            PROJECT_ROOT / "config" / "app_settings.json"
        )
        self.user_settings = self.user_settings_store.load()
        raw_voices_by_lang = self.user_settings.get("voices_by_language")
        self._voices_by_language: dict[str, str] = (
            {
                str(k).strip().lower(): str(v).strip()
                for k, v in raw_voices_by_lang.items()
                if isinstance(k, str) and isinstance(v, str) and v.strip()
            }
            if isinstance(raw_voices_by_lang, dict)
            else {}
        )
        saved_vk = self.user_settings.get("ptt_key_vk")
        self.ptt_key_vk: int | None = (
            int(saved_vk)
            if isinstance(saved_vk, (int, float)) and int(saved_vk) > 0
            else None
        )
        self.ptt_key_name: str = (
            str(self.user_settings.get("ptt_key_name") or "").strip()
            or (key_display_name(self.ptt_key_vk) if self.ptt_key_vk else "")
        )
        if self.ptt_key_vk is None:
            self.ptt_key_name = ""
        self._capturing_ptt_key = False
        self._ptt_capture_started = 0.0
        self._ptt_initialized = False
        self._devices_ready = False
        self._mic_test_running = False
        self._mic_test_stop = threading.Event()
        self._mic_level = 0.0
        self._mic_status_cache = ""
        self._icon_cache: dict[str, tk.PhotoImage | None] = {}
        self._discovered_sources: list[Any] = []
        self._source_names: list[str] = ["全部声音（系统默认输出）"]
        self._apply_api_settings_to_env()

        self.root.title(f"{APP_NAME} · {APP_TAGLINE}")
        self.root.geometry("1410x880")
        self.root.minsize(1180, 780)
        self.root.configure(bg=APP_BG)
        self.root.protocol("WM_DELETE_WINDOW", self.on_close)
        try:
            self.root.attributes("-alpha", 0.0)
        except tk.TclError:
            pass

        self._build_styles()
        self._build_layout()
        self.overlay = (
            overlay_factory(self.root)
            if overlay_factory is not None
            else SubtitleOverlay(self.root)
        )
        self._refresh_sources()
        self._refresh_microphones()
        self._refresh_output_devices()
        self._refresh_voice_options()
        self._poll_job = self.root.after(25, self._poll_events)
        self.root.after(300, self._start_background_warmup)
        self.root.after(80, lambda: apply_windows_chrome(self.root))
        self.root.bind("<Escape>", self._handle_escape, add="+")
        self._play_entry_animation()

    # ---------- layout ----------

    def _start_background_warmup(self) -> None:
        if self._warmup_started:
            return
        self._warmup_started = True
        threading.Thread(
            target=self._warm_argos_runtime, daemon=True
        ).start()
        threading.Thread(
            target=self._warm_whisper_runtime, daemon=True
        ).start()

    def _warm_argos_runtime(self) -> None:
        try:
            from pipeline.mt import warm_argos_translations

            warm_argos_translations(MODEL_ROOT / "argos")
        except Exception:
            pass

    def _warm_whisper_runtime(self) -> None:
        try:
            self._get_or_load_whisper_model()
        except Exception:
            pass

    def _get_or_load_whisper_model(self) -> Any:
        with self._whisper_model_lock:
            if self._whisper_model is None:
                from pipeline.realtime import load_local_whisper_model

                self._whisper_model = load_local_whisper_model(
                    "small",
                    MODEL_ROOT / "whisper",
                    device="auto",
                )
            return self._whisper_model

    def _apply_api_settings_to_env(self) -> None:
        mapping = {
            "baidu_api_key": "BAIDU_TRANSLATE_API_KEY",
            "baidu_secret_key": "BAIDU_TRANSLATE_SECRET_KEY",
            "volc_api_key": "VOLC_TRANSLATE_API_KEY",
        }
        for setting_key, env_name in mapping.items():
            value = str(self.user_settings.get(setting_key) or "").strip()
            if value:
                os.environ[env_name] = value

    def _save_user_settings(self) -> bool:
        try:
            self.user_settings_store.save(self.user_settings)
            return True
        except OSError as exc:
            if hasattr(self, "status_label"):
                self._set_status(f"保存本地设置失败: {exc}")
            return False

    def _tween(
        self,
        key: Any,
        duration_ms: int,
        update: Callable[[float], None],
        *,
        delay_ms: int = 0,
        easing: Callable[[float], float] = _ease_out_cubic,
        done: Callable[[], None] | None = None,
    ) -> None:
        previous = self._tween_jobs.pop(key, None)
        if previous is not None:
            try:
                self.root.after_cancel(previous)
            except tk.TclError:
                pass
        start_at = time.monotonic() + delay_ms / 1000
        duration = max(1, duration_ms)

        def tick() -> None:
            now = time.monotonic()
            if now < start_at:
                self._tween_jobs[key] = self.root.after(
                    max(1, round((start_at - now) * 1000)), tick
                )
                return
            progress = min(1.0, (now - start_at) * 1000 / duration)
            try:
                update(easing(progress))
            except tk.TclError:
                self._tween_jobs.pop(key, None)
                return
            if progress < 1:
                self._tween_jobs[key] = self.root.after(16, tick)
            else:
                self._tween_jobs.pop(key, None)
                if done is not None:
                    try:
                        done()
                    except tk.TclError:
                        pass

        tick()

    def _cancel_tween(self, key: Any) -> None:
        job = self._tween_jobs.pop(key, None)
        if job is not None:
            try:
                self.root.after_cancel(job)
            except tk.TclError:
                pass

    def _set_window_alpha(self, window: tk.Misc, alpha: float) -> None:
        try:
            window.attributes("-alpha", max(0.0, min(1.0, alpha)))
        except tk.TclError:
            pass

    def _play_entry_animation(self) -> None:
        self._tween(
            "root_alpha",
            240,
            lambda value: self._set_window_alpha(self.root, value),
            easing=_ease_out_cubic,
        )
        cards = (
            getattr(self, "sidebar_panel", None),
            getattr(self, "panel_shell", None),
            getattr(self, "area_shell", None),
        )
        for index, card in enumerate(cards):
            if card is None:
                continue
            card.set_outline(APP_BG)
            self._tween(
                ("card_outline", index),
                300,
                lambda value, panel=card: panel.set_outline(
                    _mix_color(APP_BG, CARD_BORDER, value)
                ),
                delay_ms=40 + index * 55,
                easing=_ease_out_cubic,
            )

    def _animate_widget_color(
        self, widget: tk.Widget, target: str, duration_ms: int = 160
    ) -> None:
        try:
            start = widget.cget("bg")
        except tk.TclError:
            return
        if str(start).lower() == target.lower():
            return

        self._tween(
            ("widget_bg", widget),
            duration_ms,
            lambda value: widget.configure(bg=_mix_color(start, target, value)),
            easing=_ease_out_cubic,
        )

    def _bind_button_hover(
        self, button: tk.Button, hover_color: str, base_color: str | None = None
    ) -> None:
        rest_color = base_color or button.cget("bg")
        button.bind(
            "<Enter>",
            lambda _: self._animate_widget_color(button, hover_color, 140),
            add="+",
        )
        button.bind(
            "<Leave>",
            lambda _: self._animate_widget_color(button, rest_color, 190),
            add="+",
        )
        pressed_color = _mix_color(hover_color, "#000000", 0.06)
        button.bind(
            "<ButtonPress-1>",
            lambda _: self._animate_widget_color(button, pressed_color, 70),
            add="+",
        )

        def on_release(event: tk.Event) -> None:
            inside = (
                0 <= event.x < button.winfo_width()
                and 0 <= event.y < button.winfo_height()
            )
            self._animate_widget_color(
                button, hover_color if inside else rest_color, 160
            )

        button.bind("<ButtonRelease-1>", on_release, add="+")

    def _layout_mic_menu(self, menu: RoundedPanel, height: float) -> None:
        if not menu.winfo_exists():
            return
        panel_width = max(1, self.sidebar_panel.winfo_width())
        panel_height = max(1, self.sidebar_panel.winfo_height())
        width = max(140, min(panel_width - 12, 204))
        max_height = max(80, panel_height - 124)
        clamped = max(1, min(round(height), max_height))
        bottom = max(60, panel_height - 50)
        menu.place(x=6, y=max(8, bottom - clamped), width=width, height=clamped)
        menu._current_height = float(clamped)

    def _close_mic_menu(self, menu: RoundedPanel) -> None:
        if menu.winfo_exists():
            menu.destroy()
        if getattr(self, "mic_menu", None) is menu:
            self.mic_menu = None
        if hasattr(self, "mic_button") and self.mic_button.winfo_exists():
            self._animate_widget_color(self.mic_button, SURFACE, 170)

    def _on_sidebar_configure(self, _event: tk.Event | None = None) -> None:
        menu = getattr(self, "mic_menu", None)
        if menu is not None and menu.winfo_exists():
            self._layout_mic_menu(menu, getattr(menu, "_current_height", 1.0))

    def _build_styles(self) -> None:
        style = ttk.Style()
        try:
            style.theme_use("vista")
        except tk.TclError:
            try:
                style.theme_use("clam")
            except tk.TclError:
                pass
        style.configure("TFrame", background=SURFACE)
        style.configure("Bg.TFrame", background=APP_BG)
        style.configure("TLabel", background=SURFACE, foreground="#1d1d1f", font=("Microsoft YaHei UI", 10))
        style.configure("Muted.TLabel", background=SURFACE, foreground="#86868b", font=("Microsoft YaHei UI", 9))
        style.configure("Title.TLabel", background=SURFACE, foreground="#1d1d1f", font=("Microsoft YaHei UI", 13, "bold"))
        style.configure("TCombobox", padding=(10, 7), arrowsize=13, foreground="#1d1d1f", fieldbackground="#ffffff", background="#ffffff")
        style.configure(
            "Modern.TCombobox",
            padding=(10, 7),
            arrowsize=12,
            foreground="#1d1d1f",
            fieldbackground=SURFACE_SOFT,
            background=SURFACE_SOFT,
            bordercolor="#dfe1e6",
            lightcolor="#dfe1e6",
            darkcolor="#dfe1e6",
        )
        style.map(
            "TCombobox",
            fieldbackground=[
                ("disabled", "#ffffff"),
                ("readonly", "#ffffff"),
            ],
            foreground=[
                ("disabled", "#6e6e73"),
                ("readonly", "#1d1d1f"),
            ],
            background=[
                ("disabled", "#ffffff"),
                ("readonly", "#ffffff"),
            ],
            selectbackground=[
                ("disabled", "#ffffff"),
                ("readonly", "#ffffff"),
            ],
            selectforeground=[
                ("disabled", "#1d1d1f"),
                ("readonly", "#1d1d1f"),
            ],
            arrowcolor=[
                ("disabled", "#8e8e93"),
                ("readonly", "#1d1d1f"),
            ],
        )
        style.map(
            "Modern.TCombobox",
            fieldbackground=[
                ("disabled", SURFACE_SOFT),
                ("readonly", SURFACE_SOFT),
            ],
            foreground=[
                ("disabled", MUTED),
                ("readonly", "#1d1d1f"),
            ],
            background=[
                ("disabled", SURFACE_SOFT),
                ("readonly", SURFACE_SOFT),
            ],
            selectbackground=[
                ("disabled", SURFACE_SOFT),
                ("readonly", SURFACE_SOFT),
            ],
            selectforeground=[
                ("disabled", "#1d1d1f"),
                ("readonly", "#1d1d1f"),
            ],
            arrowcolor=[
                ("disabled", "#8e8e93"),
                ("readonly", MUTED),
            ],
        )
        style.configure("TCheckbutton", background=SURFACE, foreground="#3a3a3c", font=("Microsoft YaHei UI", 9), padding=3)
        style.map(
            "TCheckbutton",
            background=[("active", SURFACE), ("disabled", SURFACE)],
            foreground=[("disabled", "#8e8e93")],
        )
        style.configure("TRadiobutton", background=SURFACE, foreground="#3a3a3c", font=("Microsoft YaHei UI", 9))
        style.map("TRadiobutton", background=[("active", SURFACE)])
        style.configure("Modern.TButton", padding=(12, 7), font=("Microsoft YaHei UI", 9), foreground="#3a3a3c", background="#ffffff", borderwidth=0)
        style.map(
            "Modern.TButton",
            background=[
                ("disabled", "#ffffff"),
                ("active", "#f2f7fe"),
                ("pressed", "#dcecff"),
            ],
            foreground=[
                ("disabled", "#8e8e93"),
                ("active", "#0071e3"),
            ],
        )
        style.configure("Compact.TButton", padding=(8, 3), font=("Microsoft YaHei UI", 9), foreground="#3a3a3c", background="#ffffff", borderwidth=0)
        style.map(
            "Compact.TButton",
            background=[
                ("disabled", "#ffffff"),
                ("active", "#f2f7fe"),
                ("pressed", "#dcecff"),
            ],
            foreground=[
                ("disabled", "#8e8e93"),
                ("active", "#0071e3"),
            ],
        )
        style.configure("Modern.Vertical.TScrollbar", troughcolor=SURFACE, background="#c7c7cc", borderwidth=0, arrowsize=12)
        style.map("Modern.Vertical.TScrollbar", background=[("active", "#8e8e93")])

    def _build_layout(self) -> None:
        self.root.columnconfigure(0, weight=0, minsize=218)
        self.root.columnconfigure(1, weight=0, minsize=382)
        self.root.columnconfigure(2, weight=1, minsize=520)
        self.root.rowconfigure(0, weight=0, minsize=74)
        self.root.rowconfigure(1, weight=1)

        self._build_topbar()
        self._build_sidebar()
        self._build_settings()
        self._build_conversation()
        self._build_history_page()
        self._build_voice_library_page()
        self._build_app_picker_page()

    def _build_topbar(self) -> None:
        bar = self.topbar = tk.Frame(self.root, bg=APP_BG)
        bar.grid(
            row=0,
            column=1,
            columnspan=2,
            sticky="ew",
            padx=(10, 18),
            pady=(10, 4),
        )
        bar.columnconfigure(0, weight=1)

        heading = tk.Frame(bar, bg=APP_BG)
        heading.grid(row=0, column=0, sticky="w")
        self.top_title_label = tk.Label(
            heading,
            text="实时翻译",
            bg=APP_BG,
            fg="#1d1d1f",
            font=(UI_FONT, 17, "bold"),
            anchor="w",
        )
        self.top_title_label.pack(anchor="w")
        self.top_subtitle_label = tk.Label(
            heading,
            text="对话、声音与字幕都可以在这一页完成设置",
            bg=APP_BG,
            fg=MUTED,
            font=(UI_FONT, 9),
            anchor="w",
        )
        self.top_subtitle_label.pack(anchor="w", pady=(1, 0))

        actions = tk.Frame(bar, bg=APP_BG)
        actions.grid(row=0, column=1, sticky="e")
        status_pill = tk.Frame(
            actions,
            bg=SURFACE,
            highlightthickness=1,
            highlightbackground="#dedfe4",
            padx=11,
            pady=6,
        )
        status_pill.pack(side="left", padx=(0, 10))
        self.status_label = tk.Label(
            status_pill,
            text="准备开始",
            bg=SURFACE,
            fg=MUTED,
            font=(UI_FONT, 9, "bold"),
        )
        self.status_label.pack()

        self.start_button = RoundedButton(
            actions,
            "▶  开始翻译",
            self.start_session,
            background=APP_BG,
            fill=ACCENT,
            hover_fill="#0065d4",
            pressed_fill="#005bbd",
            disabled_fill="#e4eaf2",
            foreground="#ffffff",
            disabled_foreground="#4f6075",
            height=44,
            radius=12,
            font=(UI_FONT, 10, "bold"),
        )
        self.start_button.configure(width=142)
        self.start_button.pack(side="left")

    def _build_sidebar(self) -> None:
        sidebar = self.sidebar_panel = RoundedPanel(
            self.root,
            background=APP_BG,
            fill=SURFACE,
            outline=CARD_BORDER,
            radius=20,
            inset=6,
        )
        sidebar.grid(
            row=0,
            column=0,
            rowspan=2,
            sticky="nsew",
            padx=(12, 6),
            pady=12,
        )
        sidebar.bind("<Configure>", self._on_sidebar_configure, add="+")

        brand = tk.Frame(sidebar.body, bg=SURFACE)
        brand.pack(fill="x", padx=(14, 10), pady=(15, 20))
        mark = tk.Canvas(
            brand,
            width=40,
            height=40,
            bg=SURFACE,
            highlightthickness=0,
            bd=0,
        )
        mark.pack(side="left", padx=(0, 10))
        _draw_rounded_polygon(
            mark,
            1,
            1,
            39,
            39,
            12,
            fill=ACCENT,
            outline="",
        )
        for index, height in enumerate((9, 17, 24, 15, 9)):
            x = 12 + index * 4
            mark.create_line(
                x,
                20 - height / 2,
                x,
                20 + height / 2,
                fill="#ffffff",
                width=3,
                capstyle=tk.ROUND,
            )
        brand_text = tk.Frame(brand, bg=SURFACE)
        brand_text.pack(side="left")
        tk.Label(
            brand_text,
            text=APP_NAME,
            bg=SURFACE,
            fg="#1d1d1f",
            font=(UI_FONT, 15, "bold"),
            anchor="w",
        ).pack(anchor="w")
        tk.Label(
            brand_text,
            text="听到彼此，说回游戏",
            bg=SURFACE,
            fg=MUTED,
            font=(UI_FONT, 8),
            anchor="w",
        ).pack(anchor="w", pady=(1, 0))

        self._nav_buttons: dict[str, tk.Button] = {}
        nav_items = [
            ("实时翻译", "⇄   ", self._show_realtime_page),
            ("音色库", "≋   ", self._show_voice_library_page),
            ("历史记录", "◷   ", self._show_history_page),
        ]
        nav = tk.Frame(sidebar.body, bg=SURFACE)
        nav.pack(fill="x", padx=7)
        for label, glyph, command in nav_items:
            active = label == "实时翻译"
            bg = ACCENT_WASH if active else SURFACE
            fg = ACCENT_TEXT if active else MUTED
            button = tk.Button(
                nav,
                text=f"{glyph}{label}",
                anchor="w",
                bg=bg,
                fg=fg,
                activebackground=ACCENT_WASH,
                activeforeground=ACCENT_TEXT,
                relief="flat",
                bd=0,
                command=command,
                font=(UI_FONT, 10, "bold" if active else "normal"),
                padx=12,
                pady=10,
                cursor="hand2",
                highlightthickness=0,
            )
            button.pack(fill="x", pady=2)
            button._nav_base_bg = bg
            button.bind(
                "<Enter>",
                lambda _event, target=button: self._animate_widget_color(
                    target, ACCENT_WASH, 140
                ),
                add="+",
            )
            button.bind(
                "<Leave>",
                lambda _event, target=button: self._animate_widget_color(
                    target, target._nav_base_bg, 190
                ),
                add="+",
            )
            self._nav_buttons[label] = button

        available_fonts = set(tkfont.families())
        if "Segoe Fluent Icons" in available_fonts:
            icon_font = "Segoe Fluent Icons"
        elif "Segoe MDL2 Assets" in available_fonts:
            icon_font = "Segoe MDL2 Assets"
        else:
            icon_font = "Segoe UI Symbol"

        status_card = tk.Frame(
            sidebar.body,
            bg=SURFACE_SOFT,
            highlightbackground="#e5e6ea",
            highlightthickness=1,
            padx=11,
            pady=10,
        )
        status_card.pack(side="bottom", fill="x", padx=8, pady=(4, 7))
        tk.Label(
            status_card,
            text="●  本地模式",
            bg=SURFACE_SOFT,
            fg=GREEN,
            font=(UI_FONT, 8, "bold"),
            anchor="w",
        ).pack(fill="x")
        tk.Label(
            status_card,
            text="faster-whisper small · 离线可用",
            bg=SURFACE_SOFT,
            fg="#1d1d1f",
            font=(UI_FONT, 8, "bold"),
            anchor="w",
        ).pack(fill="x", pady=(5, 0))
        self.model_device_label = tk.Label(
            status_card,
            text="自动选择 GPU / CPU",
            bg=SURFACE_SOFT,
            fg=MUTED,
            font=(UI_FONT, 8),
            anchor="w",
        )
        self.model_device_label.pack(fill="x", pady=(2, 0))

        icon_bar = tk.Frame(sidebar.body, bg=SURFACE)
        icon_bar.pack(side="bottom", fill="x", padx=7, pady=(0, 4))
        icon_bar.columnconfigure(0, weight=1)
        icon_bar.columnconfigure(1, weight=1)
        for column, (icon_code, label, command) in enumerate(
            (
                (0xE720, "输入设备", self._open_mic_menu),
                (0xE713, "设置", self._open_app_settings),
            )
        ):
            tool = tk.Frame(icon_bar, bg=SURFACE)
            tool.grid(row=0, column=column, sticky="ew", padx=2)
            icon_button = tk.Button(
                tool,
                text=chr(icon_code),
                bg=SURFACE,
                fg=MUTED,
                activebackground=SURFACE_SOFT,
                activeforeground=ACCENT_TEXT,
                relief="flat",
                bd=0,
                cursor="hand2",
                font=(icon_font, 14),
                command=command,
                highlightthickness=0,
            )
            icon_button.pack(pady=(1, 0))
            self._bind_button_hover(icon_button, SURFACE_SOFT)
            tk.Label(
                tool,
                text="麦克风" if label == "输入设备" else "设置",
                bg=SURFACE,
                fg=MUTED,
                font=(UI_FONT, 8),
            ).pack()
            if label == "输入设备":
                self.mic_button = icon_button
            else:
                self.settings_button = icon_button

    def _build_settings(self) -> None:
        panel_shell = self.panel_shell = RoundedPanel(
            self.root,
            background=APP_BG,
            fill=APP_BG,
            outline=APP_BG,
            radius=18,
            inset=0,
        )
        panel_shell.grid(
            row=1,
            column=1,
            sticky="nsew",
            padx=(8, 8),
            pady=(4, 12),
        )
        panel = tk.Frame(panel_shell.body, bg=APP_BG)
        panel.pack(fill="both", expand=True)

        def make_card(title: str, note: str, height: int) -> tk.Frame:
            shell = RoundedPanel(
                panel,
                background=APP_BG,
                fill=SURFACE,
                outline=CARD_BORDER,
                radius=17,
                inset=5,
                height=height,
                fixed_body_height=height - 10,
            )
            shell.pack(fill="x", pady=(0, 10))
            body = tk.Frame(shell.body, bg=SURFACE)
            body.pack(fill="both", expand=True, padx=12, pady=9)
            heading = tk.Frame(body, bg=SURFACE)
            heading.pack(fill="x", pady=(0, 8))
            tk.Label(
                heading,
                text=title,
                bg=SURFACE,
                fg="#1d1d1f",
                font=(UI_FONT, 10, "bold"),
            ).pack(side="left")
            tk.Label(
                heading,
                text=note,
                bg=SURFACE,
                fg=MUTED,
                font=(UI_FONT, 8),
            ).pack(side="right")
            return body

        # Translation direction
        direction = make_card("翻译方向", "中英互译", 132)
        language_row = tk.Frame(direction, bg=SURFACE)
        language_row.pack(fill="x")
        language_row.columnconfigure(0, weight=1, uniform="language")
        language_row.columnconfigure(1, weight=0)
        language_row.columnconfigure(2, weight=1, uniform="language")

        mine_box = tk.Frame(language_row, bg=SURFACE)
        mine_box.grid(row=0, column=0, sticky="ew")
        tk.Label(
            mine_box,
            text="我方语言",
            bg=SURFACE,
            fg=MUTED,
            font=(UI_FONT, 8),
            anchor="w",
        ).pack(fill="x")
        self.my_lang_var = tk.StringVar(value="中文")
        my_combo = ttk.Combobox(
            mine_box,
            textvariable=self.my_lang_var,
            values=list(LANGUAGES),
            state="readonly",
            style="Modern.TCombobox",
        )
        my_combo.pack(fill="x", pady=(4, 0))
        self.my_lang_var.trace_add("write", lambda *_: self._update_header())

        tk.Label(
            language_row,
            text="⇄",
            bg=SURFACE,
            fg=ACCENT_TEXT,
            font=(UI_FONT, 14, "bold"),
        ).grid(row=0, column=1, padx=8, pady=(20, 0))

        other_box = tk.Frame(language_row, bg=SURFACE)
        other_box.grid(row=0, column=2, sticky="ew")
        tk.Label(
            other_box,
            text="对方语言",
            bg=SURFACE,
            fg=MUTED,
            font=(UI_FONT, 8),
            anchor="w",
        ).pack(fill="x")
        self.other_lang_var = tk.StringVar(value="英语")
        other_combo = ttk.Combobox(
            other_box,
            textvariable=self.other_lang_var,
            values=list(LANGUAGES),
            state="readonly",
            style="Modern.TCombobox",
        )
        other_combo.pack(fill="x", pady=(4, 0))
        self.other_lang_var.trace_add("write", lambda *_: self._update_header())

        # Two independent audio channels
        channels = make_card("声音连接", "两路声音独立控制", 376)

        self.opponent_var = tk.BooleanVar(value=True)
        opponent_header = tk.Frame(channels, bg=SURFACE)
        opponent_header.pack(fill="x")
        opponent_copy = tk.Frame(opponent_header, bg=SURFACE)
        opponent_copy.pack(side="left", fill="x", expand=True)
        tk.Label(
            opponent_copy,
            text="对方的声音",
            bg=SURFACE,
            fg="#1d1d1f",
            font=(UI_FONT, 9, "bold"),
            anchor="w",
        ).pack(fill="x")
        tk.Label(
            opponent_copy,
            text="听清队友在游戏里说什么",
            bg=SURFACE,
            fg=MUTED,
            font=(UI_FONT, 8),
            anchor="w",
        ).pack(fill="x")
        ToggleSwitch(opponent_header, self.opponent_var).pack(side="right")

        opponent_details = tk.Frame(
            channels,
            bg=SURFACE_SOFT,
            highlightbackground="#ececf0",
            highlightthickness=1,
            padx=9,
            pady=7,
        )
        opponent_details.pack(fill="x", padx=(0, 0), pady=(5, 10))
        source_row = tk.Frame(opponent_details, bg=SURFACE_SOFT)
        source_row.pack(fill="x")
        tk.Label(
            source_row,
            text="声音来源",
            bg=SURFACE_SOFT,
            fg=MUTED,
            font=(UI_FONT, 8),
        ).pack(side="left")

        source_buttons = tk.Frame(source_row, bg=SURFACE_SOFT)
        source_buttons.pack(side="right")
        self.source_mode_var = tk.StringVar(value="system")
        self.source_var = tk.StringVar(value="全部声音（系统默认输出）")
        self.system_source_button = RoundedButton(
            source_buttons,
            "整机音频",
            self._select_system_source,
            background=SURFACE_SOFT,
            fill=ACCENT,
            hover_fill="#0065d4",
            pressed_fill="#005bbd",
            disabled_fill="#dfe1e6",
            foreground="#ffffff",
            disabled_foreground=MUTED,
            height=30,
            radius=9,
            font=(UI_FONT, 8, "bold"),
        )
        self.system_source_button.configure(width=78)
        self.system_source_button.pack(side="left", padx=(0, 4))
        self.application_source_button = RoundedButton(
            source_buttons,
            "选择应用",
            self._open_app_picker_page,
            background=SURFACE_SOFT,
            fill=SURFACE,
            hover_fill="#ffffff",
            pressed_fill="#e9ebef",
            disabled_fill="#eceef1",
            foreground="#1d1d1f",
            disabled_foreground=MUTED,
            height=30,
            radius=9,
            font=(UI_FONT, 8),
        )
        self.application_source_button.configure(width=78)
        self.application_source_button.pack(side="left")

        self.source_summary_label = tk.Label(
            opponent_details,
            text="全部声音（系统默认输出）",
            bg=SURFACE_SOFT,
            fg=MUTED,
            font=(UI_FONT, 8),
            anchor="w",
            justify="left",
        )
        self.source_summary_label.pack(fill="x", pady=(4, 5))

        options = tk.Frame(opponent_details, bg=SURFACE_SOFT)
        options.pack(fill="x")
        self.opponent_overlay_var = tk.BooleanVar(value=True)
        self.opponent_tts_var = tk.BooleanVar(value=False)
        opponent_options = (
            ("字幕", self.opponent_overlay_var, None),
            ("本机播报", self.opponent_tts_var, self._on_tts_toggle),
        )
        for label, variable, command in opponent_options:
            option = tk.Frame(options, bg=SURFACE_SOFT)
            option.pack(side="left", fill="x", expand=True)
            tk.Label(
                option,
                text=label,
                bg=SURFACE_SOFT,
                fg=MUTED,
                font=(UI_FONT, 8),
            ).pack(side="left")
            ToggleSwitch(
                option,
                variable,
                background=SURFACE_SOFT,
                command=command,
            ).pack(side="right")

        mine_header = tk.Frame(channels, bg=SURFACE)
        mine_header.pack(fill="x", pady=(2, 0))
        mine_copy = tk.Frame(mine_header, bg=SURFACE)
        mine_copy.pack(side="left", fill="x", expand=True)
        tk.Label(
            mine_copy,
            text="我的声音",
            bg=SURFACE,
            fg="#1d1d1f",
            font=(UI_FONT, 9, "bold"),
            anchor="w",
        ).pack(fill="x")
        tk.Label(
            mine_copy,
            text="按住说话，译音回传到游戏麦克风",
            bg=SURFACE,
            fg=MUTED,
            font=(UI_FONT, 8),
            anchor="w",
        ).pack(fill="x")
        self.mic_var = tk.BooleanVar(value=False)
        self.self_overlay_var = tk.BooleanVar(value=True)
        self.self_tts_var = tk.BooleanVar(value=False)
        ToggleSwitch(
            mine_header,
            self.self_tts_var,
            command=self._on_self_tts_toggle,
        ).pack(side="right")

        mine_details = tk.Frame(
            channels,
            bg=SURFACE_SOFT,
            highlightbackground="#ececf0",
            highlightthickness=1,
            padx=9,
            pady=6,
        )
        mine_details.pack(fill="x", pady=(5, 0))

        mine_options = tk.Frame(mine_details, bg=SURFACE_SOFT)
        mine_options.pack(fill="x")
        tk.Label(
            mine_options,
            text="我的字幕",
            bg=SURFACE_SOFT,
            fg=MUTED,
            font=(UI_FONT, 8),
        ).pack(side="left")
        ToggleSwitch(
            mine_options,
            self.self_overlay_var,
            background=SURFACE_SOFT,
        ).pack(side="left", padx=(7, 14))

        key_row = tk.Frame(mine_details, bg=SURFACE_SOFT)
        key_row.pack(fill="x", pady=(3, 0))
        tk.Label(
            key_row,
            text="说话按键",
            bg=SURFACE_SOFT,
            fg=MUTED,
            font=(UI_FONT, 8),
        ).pack(side="left")
        self.ptt_key_var = tk.StringVar(
            value=self.ptt_key_name or "未设置"
        )
        self.ptt_key_button = tk.Button(
            key_row,
            textvariable=self.ptt_key_var,
            command=self._start_ptt_key_capture,
            bg=SURFACE,
            fg="#1d1d1f",
            activebackground=ACCENT_WASH,
            activeforeground=ACCENT_TEXT,
            relief="flat",
            bd=0,
            padx=10,
            pady=4,
            cursor="hand2",
            font=(UI_FONT, 8, "bold"),
            highlightthickness=0,
        )
        self.ptt_key_button.pack(side="left", padx=(8, 3))
        tk.Button(
            key_row,
            text="清除",
            command=self._clear_ptt_key,
            bg=SURFACE_SOFT,
            fg=ACCENT_TEXT,
            activebackground=ACCENT_WASH,
            activeforeground=ACCENT_TEXT,
            relief="flat",
            bd=0,
            padx=7,
            pady=4,
            cursor="hand2",
            font=(UI_FONT, 8),
            highlightthickness=0,
        ).pack(side="left")

        mic_test_row = tk.Frame(mine_details, bg=SURFACE_SOFT)
        mic_test_row.pack(fill="x", pady=(2, 0))
        self.mic_test_button = tk.Button(
            mic_test_row,
            text="测试麦克风",
            command=self._toggle_mic_test,
            bg=SURFACE,
            fg="#1d1d1f",
            activebackground=ACCENT_WASH,
            activeforeground=ACCENT_TEXT,
            relief="flat",
            bd=0,
            padx=9,
            pady=4,
            cursor="hand2",
            font=(UI_FONT, 8),
            highlightthickness=0,
        )
        self.mic_test_button.pack(side="left")
        self.mic_test_status_label = tk.Label(
            mic_test_row,
            text=self._ptt_hint_text(),
            bg=SURFACE_SOFT,
            fg=MUTED,
            font=(UI_FONT, 8),
            anchor="w",
            justify="left",
        )
        self.mic_test_status_label.pack(
            side="left", fill="x", expand=True, padx=(8, 0)
        )
        self.mic_level_canvas = tk.Canvas(
            mine_details,
            height=4,
            bg="#dfe1e6",
            highlightthickness=0,
            bd=0,
        )
        self.mic_level_canvas.pack(fill="x", pady=(4, 0))
        self.mic_level_canvas.bind(
            "<Configure>", lambda _event: self._draw_mic_level()
        )

        # Broadcast and subtitles
        broadcast = make_card("播报与字幕", "本地合成 · 低干扰", 170)
        self.overlay_var = tk.BooleanVar(value=True)
        overlay_row = tk.Frame(broadcast, bg=SURFACE)
        overlay_row.pack(fill="x")
        overlay_copy = tk.Frame(overlay_row, bg=SURFACE)
        overlay_copy.pack(side="left", fill="x", expand=True)
        tk.Label(
            overlay_copy,
            text="桌面悬浮字幕",
            bg=SURFACE,
            fg="#1d1d1f",
            font=(UI_FONT, 9, "bold"),
            anchor="w",
        ).pack(fill="x")
        tk.Label(
            overlay_copy,
            text="置顶显示、半透明、点击穿透",
            bg=SURFACE,
            fg=MUTED,
            font=(UI_FONT, 8),
            anchor="w",
        ).pack(fill="x")
        ToggleSwitch(
            overlay_row,
            self.overlay_var,
            command=self._on_overlay_toggle,
        ).pack(side="right")

        self.home_voice_summary_label = tk.Label(
            broadcast,
            text="≋  自动双语音色 · Kokoro",
            bg=SURFACE,
            fg=MUTED,
            font=(UI_FONT, 8),
            anchor="w",
        )
        self.home_voice_summary_label.pack(fill="x", pady=(6, 7))
        broadcast_buttons = tk.Frame(broadcast, bg=SURFACE)
        broadcast_buttons.pack(fill="x")
        broadcast_buttons.columnconfigure(0, weight=1, uniform="broadcast")
        broadcast_buttons.columnconfigure(1, weight=1, uniform="broadcast")
        RoundedButton(
            broadcast_buttons,
            "预览字幕",
            self._preview_overlay,
            background=SURFACE,
            fill=SURFACE_SOFT,
            hover_fill=SURFACE_STRONG,
            pressed_fill="#e2e3e8",
            disabled_fill="#eceef1",
            foreground="#1d1d1f",
            height=34,
            radius=10,
            font=(UI_FONT, 8),
        ).grid(row=0, column=0, sticky="ew", padx=(0, 4))
        RoundedButton(
            broadcast_buttons,
            "测试我方播报",
            self._test_virtual_output,
            background=SURFACE,
            fill=SURFACE_SOFT,
            hover_fill=SURFACE_STRONG,
            pressed_fill="#e2e3e8",
            disabled_fill="#eceef1",
            foreground="#1d1d1f",
            height=34,
            radius=10,
            font=(UI_FONT, 8),
        ).grid(row=0, column=1, sticky="ew", padx=(4, 0))

        session_controls = self.home_session_controls = tk.Frame(
            panel, bg=APP_BG
        )
        session_controls.pack(fill="x", pady=(1, 0))
        session_controls.columnconfigure(0, weight=1, uniform="session_control")
        session_controls.columnconfigure(1, weight=1, uniform="session_control")
        self.pause_button = RoundedButton(
            session_controls,
            "暂停收音",
            self.toggle_pause,
            background=APP_BG,
            fill=SURFACE,
            hover_fill=SURFACE_STRONG,
            pressed_fill="#e2e3e8",
            disabled_fill="#eceef1",
            foreground="#1d1d1f",
            disabled_foreground=MUTED,
            height=38,
            radius=11,
            font=(UI_FONT, 9),
            state="disabled",
        )
        self.pause_button.grid(row=0, column=0, sticky="ew", padx=(0, 4))
        self.stop_button = RoundedButton(
            session_controls,
            "停止会话",
            self.stop_session,
            background=APP_BG,
            fill="#ffedf0",
            hover_fill="#ffdfe4",
            pressed_fill="#f9ced5",
            disabled_fill="#f3e7e9",
            foreground=RED,
            disabled_foreground="#b58a90",
            height=38,
            radius=11,
            font=(UI_FONT, 9, "bold"),
            state="disabled",
        )
        self.stop_button.grid(row=0, column=1, sticky="ew", padx=(4, 0))
        self.pause_button.grid_remove()
        self.stop_button.grid_remove()
        self._build_app_settings()
        self.mic_source_var.trace_add(
            "write", lambda *_: self._on_mic_source_changed()
        )

    def _build_app_settings(self) -> None:
        self.app_settings_window = tk.Toplevel(self.root)
        self.app_settings_window.withdraw()
        self.app_settings_window.title(f"{APP_NAME} · 设置")
        self.app_settings_window.resizable(True, True)
        self.app_settings_window.transient(self.root)
        self.app_settings_window.protocol("WM_DELETE_WINDOW", self._close_app_settings)
        self.app_settings_window.bind("<Escape>", lambda _event: self._close_app_settings())
        self.app_settings_panel = tk.Frame(self.app_settings_window, bg=SURFACE, highlightthickness=1, highlightbackground="#e5e5ea")
        self.app_settings_panel.pack(fill="both", expand=True)
        nav = tk.Frame(self.app_settings_panel, bg="#f5f5f7", width=150)
        nav.pack(side="left", fill="y")
        nav.pack_propagate(False)
        tk.Label(nav, text="设置", bg="#f5f5f7", fg="#1d1d1f", font=("Microsoft YaHei UI", 14, "bold"), anchor="w").pack(fill="x", padx=18, pady=(24, 18))
        self._settings_nav_buttons: dict[str, tk.Button] = {}
        for label in ("设置", "关于", "使用说明"):
            button = tk.Button(
                nav,
                text=label,
                anchor="w",
                bg="#e8f2fd" if label == "设置" else "#f5f5f7",
                fg="#0071e3" if label == "设置" else "#424245",
                activebackground="#e8f2fd",
                relief="flat",
                bd=0,
                padx=18,
                pady=9,
                font=("Microsoft YaHei UI", 10),
                command=lambda value=label: self._select_settings_category(value),
            )
            button.pack(fill="x", padx=8, pady=2)
            self._settings_nav_buttons[label] = button
        content_host = tk.Frame(self.app_settings_panel, bg=SURFACE)
        content_host.pack(side="left", fill="both", expand=True)
        self.settings_content_host = content_host
        settings_view = ttk.Frame(content_host)
        settings_view.pack(fill="both", expand=True)
        self.settings_view = settings_view
        settings_view.rowconfigure(0, weight=1)
        settings_view.columnconfigure(0, weight=1)
        settings_canvas = tk.Canvas(
            settings_view, bg=SURFACE, highlightthickness=0, bd=0
        )
        self.settings_canvas = settings_canvas
        settings_canvas.grid(row=0, column=0, sticky="nsew")
        settings_scrollbar = ttk.Scrollbar(
            settings_view,
            style="Modern.Vertical.TScrollbar",
            command=settings_canvas.yview,
        )
        settings_scrollbar.grid(row=0, column=1, sticky="ns")
        settings_canvas.configure(yscrollcommand=settings_scrollbar.set)
        content = ttk.Frame(settings_canvas, padding=20)
        content_window = settings_canvas.create_window(
            (0, 0), window=content, anchor="nw"
        )
        content.bind(
            "<Configure>",
            lambda _event: settings_canvas.configure(
                scrollregion=settings_canvas.bbox("all")
            ),
        )
        settings_canvas.bind(
            "<Configure>",
            lambda event: settings_canvas.itemconfigure(
                content_window, width=event.width
            ),
        )
        self.settings_home = content
        header = ttk.Frame(content)
        header.pack(fill="x", pady=(0, 18))
        ttk.Label(header, text="设置", style="Title.TLabel").pack(side="left")
        ttk.Button(header, text="关闭设置", style="Modern.TButton", command=self._close_app_settings).pack(side="right")

        ttk.Label(content, text="语音与设备", style="Title.TLabel").pack(anchor="w", pady=(0, 8))
        ttk.Label(content, text="我方输入麦克风", style="Muted.TLabel").pack(anchor="w")
        self.mic_source_var = tk.StringVar(value="系统默认麦克风")
        self.mic_combo = ttk.Combobox(content, textvariable=self.mic_source_var, state="readonly")
        self.mic_combo.pack(fill="x", pady=(4, 12))
        ttk.Label(content, text="语音播报输出设备", style="Muted.TLabel").pack(anchor="w")
        self.output_device_var = tk.StringVar(value="系统默认输出设备")
        self.output_combo = ttk.Combobox(
            content,
            textvariable=self.output_device_var,
            values=["系统默认输出设备"],
            state="readonly",
        )
        self.output_combo.pack(fill="x", pady=(4, 12))
        self.output_combo.bind(
            "<<ComboboxSelected>>",
            lambda _event: self._on_output_device_changed(),
        )
        ttk.Label(content, text="虚拟麦克风输出设备（我方播报）", style="Muted.TLabel").pack(anchor="w")
        self.virtual_output_var = tk.StringVar(value="未选择")
        self.virtual_output_combo = ttk.Combobox(
            content,
            textvariable=self.virtual_output_var,
            values=["未选择"],
            state="readonly",
        )
        self.virtual_output_combo.pack(fill="x", pady=(4, 4))
        self.virtual_output_combo.bind(
            "<<ComboboxSelected>>",
            lambda _event: self._on_virtual_output_changed(),
        )
        self.virtual_input_hint = ttk.Label(
            content,
            text="在游戏或语音软件中选择与该虚拟音频设备配套的麦克风输入。",
            style="Muted.TLabel",
            wraplength=620,
            justify="left",
        )
        self.virtual_input_hint.pack(anchor="w", pady=(0, 12))
        virtual_actions = ttk.Frame(content)
        virtual_actions.pack(anchor="w", pady=(0, 4))
        self.virtual_test_button = ttk.Button(
            virtual_actions,
            text="测试我方播报",
            style="Compact.TButton",
            command=self._test_virtual_output,
        )
        self.virtual_test_button.pack(side="left")
        ttk.Button(
            virtual_actions,
            text="查看虚拟声卡安装说明",
            style="Compact.TButton",
            command=lambda: self._select_settings_category("使用说明"),
        ).pack(side="left", padx=(8, 0))
        self.virtual_test_status_label = ttk.Label(
            content,
            text="测试会用所选设备播放一句英文，请确认对方是否能听到。",
            style="Muted.TLabel",
            wraplength=620,
            justify="left",
        )
        self.virtual_test_status_label.pack(anchor="w", pady=(0, 12))
        ttk.Label(content, text="翻译服务", style="Muted.TLabel").pack(anchor="w")
        self.translator_var = tk.StringVar(value="本地 Argos（离线）")
        self.translator_combo = ttk.Combobox(
            content,
            textvariable=self.translator_var,
            values=list(TRANSLATORS),
            state="readonly",
        )
        self.translator_combo.pack(fill="x", pady=(4, 6))
        self.translator_combo.bind(
            "<<ComboboxSelected>>",
            lambda _event: self._on_translator_changed(),
        )
        self.fallback_var = tk.BooleanVar(value=True)
        ttk.Checkbutton(content, text="在线失败时回退本地 Argos", variable=self.fallback_var).pack(anchor="w")

        api_box = tk.Frame(
            content,
            bg="#f5f5f7",
            highlightthickness=1,
            highlightbackground="#e5e5ea",
            padx=12,
            pady=10,
        )
        api_box.pack(fill="x", pady=(10, 0))
        tk.Label(
            api_box,
            text="在线翻译 API 配置",
            bg="#f5f5f7",
            fg="#1d1d1f",
            font=("Microsoft YaHei UI", 10, "bold"),
            anchor="w",
        ).pack(fill="x")
        self.api_hint_label = tk.Label(
            api_box,
            text="",
            bg="#f5f5f7",
            fg="#6e6e73",
            font=("Microsoft YaHei UI", 8),
            anchor="w",
            justify="left",
            wraplength=590,
        )
        self.api_hint_label.pack(fill="x", pady=(2, 6))
        self.api_fields_host = tk.Frame(api_box, bg="#f5f5f7")
        self.api_fields_host.pack(fill="x")

        def setting_value(setting_key: str, env_name: str) -> str:
            return str(
                self.user_settings.get(setting_key)
                or os.environ.get(env_name, "")
                or ""
            )

        def add_api_entry(
            parent: tk.Misc, label: str, variable: tk.StringVar
        ) -> None:
            row = tk.Frame(parent, bg="#f5f5f7")
            row.pack(fill="x", pady=2)
            tk.Label(
                row,
                text=label,
                width=13,
                anchor="w",
                bg="#f5f5f7",
                fg="#424245",
                font=("Microsoft YaHei UI", 9),
            ).pack(side="left")
            ttk.Entry(row, textvariable=variable).pack(
                side="left", fill="x", expand=True
            )

        self.baidu_api_key_var = tk.StringVar(
            value=setting_value(
                "baidu_api_key", "BAIDU_TRANSLATE_API_KEY"
            )
        )
        self.baidu_secret_key_var = tk.StringVar(
            value=setting_value(
                "baidu_secret_key", "BAIDU_TRANSLATE_SECRET_KEY"
            )
        )
        self.volc_api_key_var = tk.StringVar(
            value=setting_value("volc_api_key", "VOLC_TRANSLATE_API_KEY")
        )

        self.baidu_fields = tk.Frame(self.api_fields_host, bg="#f5f5f7")
        add_api_entry(self.baidu_fields, "API Key", self.baidu_api_key_var)
        add_api_entry(
            self.baidu_fields, "Secret Key", self.baidu_secret_key_var
        )
        baidu_buttons = tk.Frame(self.baidu_fields, bg="#f5f5f7")
        baidu_buttons.pack(fill="x", pady=(6, 0))
        ttk.Button(
            baidu_buttons,
            text="打开百度智能云控制台",
            style="Compact.TButton",
            command=lambda: self._open_external_url(
                "https://console.bce.baidu.com/ai/#/ai/mt/overview/index"
            ),
        ).pack(side="left")
        ttk.Button(
            baidu_buttons,
            text="保存 API 密钥",
            style="Compact.TButton",
            command=self._save_api_settings,
        ).pack(side="right")

        self.volc_fields = tk.Frame(self.api_fields_host, bg="#f5f5f7")
        add_api_entry(self.volc_fields, "API Key", self.volc_api_key_var)
        volc_buttons = tk.Frame(self.volc_fields, bg="#f5f5f7")
        volc_buttons.pack(fill="x", pady=(6, 0))
        ttk.Button(
            volc_buttons,
            text="打开火山引擎语音控制台",
            style="Compact.TButton",
            command=lambda: self._open_external_url(
                "https://console.volcengine.com/speech/app"
            ),
        ).pack(side="left")
        ttk.Button(
            volc_buttons,
            text="保存 API 密钥",
            style="Compact.TButton",
            command=self._save_api_settings,
        ).pack(side="right")

        self.local_api_hint = tk.Label(
            self.api_fields_host,
            text="本地 Argos 离线翻译无需 API Key。",
            bg="#f5f5f7",
            fg="#6e6e73",
            font=("Microsoft YaHei UI", 9),
            anchor="w",
        )
        self.api_status_label = tk.Label(
            api_box,
            text="",
            bg="#f5f5f7",
            fg="#6e6e73",
            font=("Microsoft YaHei UI", 8),
            anchor="w",
            justify="left",
        )
        self.api_status_label.pack(fill="x", pady=(6, 0))
        self._on_translator_changed()
        self._build_help_page(content_host)
        self._build_about_page(content_host)

        def scroll_settings(event: tk.Event) -> str:
            if getattr(event, "num", None) == 4:
                steps = -1
            elif getattr(event, "num", None) == 5:
                steps = 1
            else:
                delta = getattr(event, "delta", 0)
                steps = -1 if delta > 0 else 1 if delta < 0 else 0
            if steps:
                settings_canvas.yview_scroll(steps, "units")
            return "break"

        def bind_settings_wheel(widget: tk.Widget) -> None:
            widget.bind("<MouseWheel>", scroll_settings, add="+")
            widget.bind("<Button-4>", scroll_settings, add="+")
            widget.bind("<Button-5>", scroll_settings, add="+")
            for child in widget.winfo_children():
                bind_settings_wheel(child)

        bind_settings_wheel(content)

    def _select_settings_category(self, category: str) -> None:
        self._show_settings_home()
        self._set_settings_nav_active(category)
        if category == "关于":
            self.app_settings_window.title(f"关于 {APP_NAME}")
            self.settings_view.pack_forget()
            self.about_page.pack(fill="both", expand=True)
        elif category == "使用说明":
            self.app_settings_window.title(f"{APP_NAME} · 使用说明")
            self.settings_view.pack_forget()
            self.help_page.pack(fill="both", expand=True)
            self._refresh_virtual_device_help()
        else:
            self.app_settings_window.title(f"{APP_NAME} · 设置")

    def _set_settings_nav_active(self, label: str) -> None:
        for name, button in getattr(self, "_settings_nav_buttons", {}).items():
            active = name == label
            button.configure(
                bg="#e8f2fd" if active else "#f5f5f7",
                fg="#0071e3" if active else "#424245",
            )

    def _on_translator_changed(self) -> None:
        if not hasattr(self, "baidu_fields"):
            return
        for widget in (
            self.baidu_fields,
            self.volc_fields,
            self.local_api_hint,
        ):
            widget.pack_forget()
        provider = TRANSLATORS.get(self.translator_var.get(), "argos")
        if provider == "baidu":
            self.api_hint_label.configure(
                text=(
                    "在百度智能云控制台 → 翻译 → 创建应用，填写 API Key 和 Secret Key。"
                    "密钥只保存在本机 config/app_settings.json，不会提交到 GitHub。"
                )
            )
            self.baidu_fields.pack(fill="x")
        elif provider == "volc":
            self.api_hint_label.configure(
                text=(
                    "在火山引擎控制台 → 语音技术 → 创建应用，填写翻译服务 API Key。"
                    "密钥只保存在本机 config/app_settings.json，不会提交到 GitHub。"
                )
            )
            self.volc_fields.pack(fill="x")
        else:
            self.api_hint_label.configure(
                text="本地 Argos 离线翻译不联网，不需要填写 API Key。"
            )
            self.local_api_hint.pack(fill="x")
        if hasattr(self, "api_status_label"):
            self.api_status_label.configure(text="")

    def _save_api_settings(self) -> None:
        provider = TRANSLATORS.get(self.translator_var.get(), "argos")
        if provider == "baidu":
            missing = [
                label
                for label, value in (
                    ("API Key", self.baidu_api_key_var.get().strip()),
                    ("Secret Key", self.baidu_secret_key_var.get().strip()),
                )
                if not value
            ]
        elif provider == "volc":
            missing = (
                []
                if self.volc_api_key_var.get().strip()
                else ["API Key"]
            )
        else:
            missing = []
        if missing:
            if hasattr(self, "api_status_label"):
                self.api_status_label.configure(
                    text="请先填写：" + "、".join(missing),
                    fg="#dc2626",
                )
            return
        self.user_settings.update(
            {
                "baidu_api_key": self.baidu_api_key_var.get().strip(),
                "baidu_secret_key": self.baidu_secret_key_var.get().strip(),
                "volc_api_key": self.volc_api_key_var.get().strip(),
            }
        )
        self._apply_api_settings_to_env()
        if self._save_user_settings():
            if hasattr(self, "api_status_label"):
                self.api_status_label.configure(
                    text="已保存到本机，下一次开始翻译时生效。",
                    fg="#15803d",
                )
            self._set_status("翻译 API 密钥已保存到本机")

    def _build_help_page(self, content_host: tk.Frame) -> None:
        page = self.help_page = ttk.Frame(content_host)
        header = ttk.Frame(page, padding=(20, 18, 20, 10))
        header.pack(fill="x")
        ttk.Label(header, text="使用说明", style="Title.TLabel").pack(side="left")
        ttk.Button(
            header,
            text="关闭设置",
            style="Modern.TButton",
            command=self._close_app_settings,
        ).pack(side="right")

        body = ttk.Frame(page)
        body.pack(fill="both", expand=True, padx=20, pady=(0, 16))
        body.rowconfigure(0, weight=1)
        body.columnconfigure(0, weight=1)
        canvas = tk.Canvas(body, bg=SURFACE, highlightthickness=0, bd=0)
        canvas.grid(row=0, column=0, sticky="nsew")
        scrollbar = ttk.Scrollbar(
            body,
            style="Modern.Vertical.TScrollbar",
            command=canvas.yview,
        )
        scrollbar.grid(row=0, column=1, sticky="ns")
        canvas.configure(yscrollcommand=scrollbar.set)
        content = tk.Frame(canvas, bg=SURFACE)
        content_window = canvas.create_window(
            (0, 0), window=content, anchor="nw"
        )
        content.bind(
            "<Configure>",
            lambda _event: canvas.configure(
                scrollregion=canvas.bbox("all")
            ),
        )
        canvas.bind(
            "<Configure>",
            lambda event: canvas.itemconfigure(
                content_window, width=event.width
            ),
        )

        def scroll_help(event: tk.Event) -> str:
            if getattr(event, "num", None) == 4:
                steps = -1
            elif getattr(event, "num", None) == 5:
                steps = 1
            else:
                delta = getattr(event, "delta", 0)
                steps = -1 if delta > 0 else 1 if delta < 0 else 0
            if steps:
                canvas.yview_scroll(steps, "units")
            return "break"

        status_card = tk.Frame(
            content,
            bg="#f5f5f7",
            highlightthickness=1,
            highlightbackground="#e5e5ea",
            padx=14,
            pady=12,
        )
        status_card.pack(fill="x", pady=(0, 12))
        tk.Label(
            status_card,
            text="虚拟音频设备状态",
            bg="#f5f5f7",
            fg="#1d1d1f",
            font=("Microsoft YaHei UI", 11, "bold"),
            anchor="w",
        ).pack(fill="x")
        self.virtual_help_status_label = tk.Label(
            status_card,
            text="正在检测...",
            bg="#f5f5f7",
            fg="#0071e3",
            font=("Microsoft YaHei UI", 9),
            anchor="w",
            justify="left",
            wraplength=600,
        )
        self.virtual_help_status_label.pack(fill="x", pady=(6, 10))
        status_buttons = tk.Frame(status_card, bg="#f5f5f7")
        status_buttons.pack(fill="x")
        ttk.Button(
            status_buttons,
            text="重新检测",
            style="Compact.TButton",
            command=self._redetect_virtual_audio,
        ).pack(side="left")
        ttk.Button(
            status_buttons,
            text="打开 VB-CABLE 官方页面",
            style="Compact.TButton",
            command=lambda: self._open_external_url(
                "https://vb-audio.com/Cable/"
            ),
        ).pack(side="left", padx=(8, 0))
        ttk.Button(
            status_buttons,
            text="打开 VoiceMeeter 官网",
            style="Compact.TButton",
            command=lambda: self._open_external_url(
                "https://vb-audio.com/Voicemeeter/"
            ),
        ).pack(side="left", padx=(8, 0))

        subtitle_card = tk.Frame(
            content,
            bg="#fbfbfd",
            highlightthickness=1,
            highlightbackground="#e5e5ea",
            padx=14,
            pady=12,
        )
        subtitle_card.pack(fill="x", pady=(0, 12))
        tk.Label(
            subtitle_card,
            text="悬浮字幕",
            bg="#fbfbfd",
            fg="#1d1d1f",
            font=("Microsoft YaHei UI", 11, "bold"),
            anchor="w",
        ).pack(fill="x")
        for text in (
            "在“实时翻译”勾选“悬浮字幕（置顶、半透明、点击穿透）”，桌面底部会显示对方和我方双栏字幕；点击旁边的“预览”按钮可以先查看示例。",
            "字幕较长时会自动换行，并在不超出你设置字号的前提下自动适配大小，确保整句译文完整显示。",
            "鼠标点击字幕条右上角齿轮，可调整背景颜色、字体颜色、不透明度、字体、位置与尺寸，以及只显示对方或我方。",
            "如果只想看中文译文，可在齿轮设置中勾选“对方只显示译文（隐藏原文）”。",
            "按住字幕条顶部中间的圆点柄可以移动到屏幕任意位置；把鼠标移到字幕框四个角，会出现缩放手柄，按住拖动即可自由放大缩小。",
            "字幕条开启点击穿透，不会挡住游戏鼠标操作；要关闭字幕条，在实时翻译里取消勾选“悬浮字幕”即可。",
        ):
            tk.Label(
                subtitle_card,
                text=text,
                bg="#fbfbfd",
                fg="#424245",
                font=("Microsoft YaHei UI", 9),
                anchor="w",
                justify="left",
                wraplength=600,
            ).pack(fill="x", pady=(5, 0))
        ttk.Button(
            subtitle_card,
            text="预览悬浮字幕",
            style="Modern.TButton",
            command=self._preview_overlay,
        ).pack(anchor="w", pady=(10, 0))

        def add_guide_card(
            title: str,
            paragraphs: list[str],
            *,
            button_text: str | None = None,
            url: str | None = None,
        ) -> None:
            card = tk.Frame(
                content,
                bg="#fbfbfd",
                highlightthickness=1,
                highlightbackground="#e5e5ea",
                padx=14,
                pady=12,
            )
            card.pack(fill="x", pady=(0, 10))
            tk.Label(
                card,
                text=title,
                bg="#fbfbfd",
                fg="#1d1d1f",
                font=("Microsoft YaHei UI", 11, "bold"),
                anchor="w",
            ).pack(fill="x")
            for paragraph in paragraphs:
                tk.Label(
                    card,
                    text=paragraph,
                    bg="#fbfbfd",
                    fg="#424245",
                    font=("Microsoft YaHei UI", 9),
                    anchor="w",
                    justify="left",
                    wraplength=600,
                ).pack(fill="x", pady=(5, 0))
            if button_text and url:
                ttk.Button(
                    card,
                    text=button_text,
                    style="Modern.TButton",
                    command=lambda target=url: self._open_external_url(target),
                ).pack(anchor="w", pady=(10, 0))

        add_guide_card(
            "首选推荐 · VB-CABLE",
            [
                "免费（Donationware），Windows 10/11 驱动已签名。安装后会提供 CABLE Input（播放端）和 CABLE Output（麦克风端）。",
                "新版的「设置 → 声音」可按需打开随附的原版 VB-CABLE 安装程序。也可以从 VB-Audio 官网下载。",
                "安装步骤：1. 打开官网下载 Windows 安装包并解压；2. 右键以管理员身份运行安装程序并重启电脑；3. 回到本软件“设置 → 虚拟麦克风输出设备”选择 CABLE Input；4. 在游戏或语音软件中把 CABLE Output 选为麦克风。",
                "VB-CABLE 由 VB-Audio 提供，采用 Donationware 模式，欢迎自愿支持。",
            ],
            button_text="打开 VB-CABLE 官方下载页",
            url="https://vb-audio.com/Cable/",
        )
        add_guide_card(
            "可选 · VoiceMeeter",
            [
                "适合已经在使用 VoiceMeeter 做混音或多路音频路由的用户。它自带虚拟音频设备，但配置比 VB-CABLE 复杂。",
                "如果只是需要把翻译后的语音输出为游戏麦克风，优先安装 VB-CABLE 即可。",
            ],
            button_text="打开 VoiceMeeter 官网",
            url="https://vb-audio.com/Voicemeeter/",
        )
        warning_card = tk.Frame(
            content,
            bg="#fff7ed",
            highlightthickness=1,
            highlightbackground="#fed7aa",
            padx=14,
            pady=12,
        )
        warning_card.pack(fill="x", pady=(0, 8))
        tk.Label(
            warning_card,
            text="安全提醒：不要关闭 Windows 安全启动或开启测试签名来安装来源不明的虚拟声卡。只从官方渠道下载驱动；安装虚拟声卡通常需要管理员权限并重启电脑。",
            bg="#fff7ed",
            fg="#9a3412",
            font=("Microsoft YaHei UI", 9),
            anchor="w",
            justify="left",
            wraplength=600,
        ).pack(fill="x")

        def bind_scroll(widget: tk.Widget) -> None:
            widget.bind("<MouseWheel>", scroll_help, add="+")
            widget.bind("<Button-4>", scroll_help, add="+")
            widget.bind("<Button-5>", scroll_help, add="+")
            for child in widget.winfo_children():
                bind_scroll(child)

        bind_scroll(content)

    def _open_external_url(self, url: str) -> None:
        try:
            webbrowser.open(url, new=2)
        except Exception as exc:
            self._set_status(f"无法打开链接: {exc}")

    def _redetect_virtual_audio(self) -> None:
        self._refresh_output_devices()
        self._refresh_virtual_device_help()

    def _refresh_virtual_device_help(self) -> None:
        if not hasattr(self, "virtual_help_status_label"):
            return
        from virtual_audio.routing import is_virtual_device

        virtual_outputs = [
            label
            for label in self.virtual_output_map
            if label != "未选择" and is_virtual_device(label)
        ]
        matches = [
            (label, self.virtual_input_map.get(label, ""))
            for label in virtual_outputs
            if self.virtual_input_map.get(label)
        ]
        if matches:
            lines = ["已检测到虚拟音频设备："]
            lines.extend(
                f"• {output} → {microphone}"
                for output, microphone in matches[:4]
            )
            lines.append(
                "请在“设置 → 虚拟麦克风输出设备”选择播放端，并在游戏或语音软件中选择配套麦克风端。"
            )
            self.virtual_help_status_label.configure(
                text="\n".join(lines), fg="#15803d"
            )
            return
        if virtual_outputs:
            self.virtual_help_status_label.configure(
                text=(
                    "检测到虚拟输出端，但未匹配到配套麦克风端："
                    f"{virtual_outputs[0]}。请确认驱动安装完整并重启电脑后重新检测。"
                ),
                fg="#b45309",
            )
            return
        self.virtual_help_status_label.configure(
            text=(
                "尚未检测到虚拟音频设备。推荐安装 VB-CABLE 官方版本；"
                "安装并重启后点击“重新检测”。"
            ),
            fg="#b45309",
        )

    def _build_about_page(self, content_host: tk.Frame) -> None:
        page = self.about_page = ttk.Frame(content_host)
        header = ttk.Frame(page, padding=(20, 18, 20, 10))
        header.pack(fill="x")
        ttk.Label(header, text=f"关于{APP_NAME}", style="Title.TLabel").pack(
            side="left"
        )
        ttk.Button(
            header,
            text="关闭设置",
            style="Modern.TButton",
            command=self._close_app_settings,
        ).pack(side="right")

        body = ttk.Frame(page)
        body.pack(fill="both", expand=True, padx=20, pady=(0, 16))
        body.rowconfigure(0, weight=1)
        body.columnconfigure(0, weight=1)
        canvas = tk.Canvas(body, bg=SURFACE, highlightthickness=0, bd=0)
        canvas.grid(row=0, column=0, sticky="nsew")
        scrollbar = ttk.Scrollbar(
            body,
            style="Modern.Vertical.TScrollbar",
            command=canvas.yview,
        )
        scrollbar.grid(row=0, column=1, sticky="ns")
        canvas.configure(yscrollcommand=scrollbar.set)
        content = tk.Frame(canvas, bg=SURFACE)
        content_window = canvas.create_window(
            (0, 0), window=content, anchor="nw"
        )
        content.bind(
            "<Configure>",
            lambda _event: canvas.configure(
                scrollregion=canvas.bbox("all")
            ),
        )
        canvas.bind(
            "<Configure>",
            lambda event: canvas.itemconfigure(
                content_window, width=event.width
            ),
        )

        def scroll_about(event: tk.Event) -> str:
            if getattr(event, "num", None) == 4:
                steps = -1
            elif getattr(event, "num", None) == 5:
                steps = 1
            else:
                delta = getattr(event, "delta", 0)
                steps = -1 if delta > 0 else 1 if delta < 0 else 0
            if steps:
                canvas.yview_scroll(steps, "units")
            return "break"

        brand_card = tk.Frame(
            content,
            bg="#f5f5f7",
            highlightthickness=1,
            highlightbackground="#e5e5ea",
            padx=16,
            pady=14,
        )
        brand_card.pack(fill="x", pady=(0, 12))
        tk.Label(
            brand_card,
            text=APP_NAME,
            bg="#f5f5f7",
            fg="#1d1d1f",
            font=("Microsoft YaHei UI", 20, "bold"),
            anchor="w",
        ).pack(fill="x")
        tk.Label(
            brand_card,
            text=f"{APP_TAGLINE} · 版本 {APP_VERSION}",
            bg="#f5f5f7",
            fg="#6e6e73",
            font=("Microsoft YaHei UI", 9),
            anchor="w",
        ).pack(fill="x", pady=(2, 8))
        tk.Label(
            brand_card,
            text=(
                "本地优先的双向游戏语音翻译工具：实时双语字幕、"
                "翻译语音播报、按住说话翻译与桌面悬浮字幕。"
            ),
            bg="#f5f5f7",
            fg="#424245",
            font=("Microsoft YaHei UI", 9),
            anchor="w",
            justify="left",
            wraplength=600,
        ).pack(fill="x")

        def add_section(
            title: str,
            lines: list[str],
            *,
            footer: bool = False,
        ) -> None:
            card = tk.Frame(
                content,
                bg="#fbfbfd",
                highlightthickness=1,
                highlightbackground="#e5e5ea",
                padx=16,
                pady=13,
            )
            card.pack(fill="x", pady=(0, 12))
            tk.Label(
                card,
                text=title,
                bg="#fbfbfd",
                fg="#1d1d1f",
                font=("Microsoft YaHei UI", 11, "bold"),
                anchor="w",
            ).pack(fill="x")
            for line in lines:
                tk.Label(
                    card,
                    text=line,
                    bg="#fbfbfd",
                    fg="#424245",
                    font=("Microsoft YaHei UI", 9),
                    anchor="w",
                    justify="left",
                    wraplength=600,
                ).pack(fill="x", pady=(6, 0))
            if footer:
                ttk.Button(
                    card,
                    text="打开详细使用说明",
                    style="Modern.TButton",
                    command=lambda: self._select_settings_category("使用说明"),
                ).pack(anchor="w", pady=(10, 0))

        add_section(
            "使用说明书",
            [
                "1.首次使用：点击左下角麦克风图标选择我方输入设备；打开设置选择语音播报输出设备、虚拟麦克风输出设备和翻译服务；使用百度/火山在线翻译时在设置中填写 API Key。",
                "2.对方语音：勾选对方语音翻译、字幕和语音播报；“扬声器来源”点击“整机音频”采集系统全部声音，点击“选择应用”进入应用选择页并只采集所选软件。",
                "3.我方语音：先点击“说话按键”设置键位并勾选“按键说话（我方语音翻译）”；点击“测试麦克风”可检查有没有声音。按住该键说话时，悬浮字幕先显示识别原文，翻译完成后再补上译文；未设置按键时不会开麦。",
                "4.悬浮字幕：在实时翻译点击“预览”；顶部中间六点拖动位置，四个角拖动缩放，右上角齿轮实时调整颜色、透明度、字体与显示内容，修改后自动保存。",
                "5.虚拟声卡：回传游戏麦克风时需要可用虚拟音频设备。可在新版的「设置 → 声音」打开 VB-CABLE 官方安装程序，安装后重启 Windows。",
            ],
        )
        add_section(
            "注意事项与隐私",
            [
                "• 本地离线模式不会把识别文本发送到云端；选择百度或火山在线翻译时，识别文本会发送到对应服务商，API Key 由用户自行申请并保存在本机，请勿把密钥提交到 GitHub。",
                "• 历史记录仅保存翻译文本到项目目录 config/history.json，不保存原始游戏音频或麦克风录音；删除该文件即可清空历史。",
                "• 整机音频模式下播放本机译文时会暂停采集，避免回声循环；建议把游戏输出和播报输出分到不同设备。",
                "• 软件不注入游戏进程，但部分游戏的反作弊、DRM 或独占音频模式可能限制系统混音或虚拟麦克风，请遵守游戏与语音软件的使用规则。",
                "• 不要关闭 Windows 安全启动或开启测试签名来安装来源不明的虚拟声卡驱动；只从官方渠道下载驱动。",
                "• 第三方模型与依赖许可证见 THIRD_PARTY_NOTICES.md；本软件与任何第三方语音或音频产品均无隶属或合作关系。",
            ],
            footer=True,
        )
        add_section(
            "快捷操作",
            [
                "说话按键：按住说话并翻译我方语音 · 顶部中间六点：移动悬浮字幕 · 四个角：拖动缩放 · 右上角齿轮：字幕样式设置 · 悬浮字幕本体点击穿透。",
            ],
        )

        def bind_scroll(widget: tk.Widget) -> None:
            widget.bind("<MouseWheel>", scroll_about, add="+")
            widget.bind("<Button-4>", scroll_about, add="+")
            widget.bind("<Button-5>", scroll_about, add="+")
            for child in widget.winfo_children():
                bind_scroll(child)

        bind_scroll(content)

    def _build_voice_library_page(self) -> None:
        from pipeline.voices import EXTRA_VOICE_PACKS

        shell = self.voice_library_shell = RoundedPanel(
            self.root,
            background=APP_BG,
            fill=SURFACE,
            outline=CARD_BORDER,
            radius=CARD_RADIUS,
            inset=6,
        )
        page = self.voice_library_page = ttk.Frame(shell.body, padding=(22, 14))
        page.pack(fill="both", expand=True)

        columns = ttk.Frame(page)
        columns.pack(fill="both", expand=True)
        columns.rowconfigure(0, weight=1)
        columns.columnconfigure(0, weight=0, minsize=294)
        columns.columnconfigure(1, weight=1)

        left = ttk.Frame(columns)
        left.grid(row=0, column=0, sticky="nsew", padx=(0, 14))

        applied_card = tk.Frame(
            left,
            bg="#f5f5f7",
            highlightthickness=1,
            highlightbackground="#e5e5ea",
            padx=14,
            pady=12,
        )
        applied_card.pack(fill="x")
        tk.Label(
            applied_card,
            text="译文音色",
            bg="#f5f5f7",
            fg="#1d1d1f",
            font=("Microsoft YaHei UI", 13, "bold"),
            anchor="w",
        ).pack(fill="x")
        tk.Label(
            applied_card,
            text="中文 / 英文共用",
            bg="#f5f5f7",
            fg="#6e6e73",
            font=("Microsoft YaHei UI", 9),
            anchor="w",
        ).pack(fill="x", pady=(1, 8))
        self.voice_applied_label = tk.Label(
            applied_card,
            text="正在读取音色...",
            bg="#f5f5f7",
            fg="#0071e3",
            font=("Microsoft YaHei UI", 11, "bold"),
            anchor="w",
            justify="left",
            wraplength=245,
        )
        self.voice_applied_label.pack(fill="x")
        ttk.Button(
            applied_card,
            text="试听当前音色",
            style="Modern.TButton",
            command=self._preview_voice,
        ).pack(anchor="w", pady=(10, 0))

        pack_card = tk.Frame(
            left,
            bg="#f5f5f7",
            highlightthickness=1,
            highlightbackground="#e5e5ea",
            padx=14,
            pady=12,
        )
        pack_card.pack(fill="both", expand=True, pady=(12, 0))
        tk.Label(
            pack_card,
            text="音色包与导入",
            bg="#f5f5f7",
            fg="#1d1d1f",
            font=("Microsoft YaHei UI", 11, "bold"),
            anchor="w",
        ).pack(fill="x")
        tk.Label(
            pack_card,
            text="下载免费的开放许可音色包，或导入从 GitHub / HuggingFace 下载的 Kokoro 兼容 ZIP 音色包。",
            bg="#f5f5f7",
            fg="#6e6e73",
            font=("Microsoft YaHei UI", 8),
            anchor="w",
            justify="left",
            wraplength=245,
        ).pack(anchor="w", pady=(2, 8))
        self._voice_pack_status_labels: dict[str, tk.Label] = {}
        self._voice_pack_buttons: dict[str, ttk.Button] = {}
        for pack_id, pack in EXTRA_VOICE_PACKS.items():
            card = tk.Frame(
                pack_card,
                bg="#fbfbfd",
                highlightthickness=1,
                highlightbackground="#e5e5ea",
                padx=10,
                pady=8,
            )
            card.pack(fill="x", pady=(0, 10))
            tk.Label(
                card,
                text=pack.title,
                bg="#fbfbfd",
                fg="#1d1d1f",
                font=("Microsoft YaHei UI", 9, "bold"),
                anchor="w",
            ).pack(fill="x")
            tk.Label(
                card,
                text=pack.description,
                bg="#fbfbfd",
                fg="#424245",
                font=("Microsoft YaHei UI", 8),
                anchor="w",
                justify="left",
                wraplength=230,
            ).pack(fill="x", pady=(2, 2))
            tk.Label(
                card,
                text=f"来源：{pack.source_url}",
                bg="#fbfbfd",
                fg="#6e6e73",
                font=("Microsoft YaHei UI", 7),
                anchor="w",
                justify="left",
                wraplength=230,
            ).pack(fill="x")
            bottom = tk.Frame(card, bg="#fbfbfd")
            bottom.pack(fill="x", pady=(6, 0))
            status = tk.Label(
                bottom,
                text="",
                bg="#fbfbfd",
                fg="#6e6e73",
                font=("Microsoft YaHei UI", 7),
                anchor="w",
                justify="left",
                wraplength=160,
            )
            status.pack(side="left", fill="x", expand=True)
            button = ttk.Button(
                bottom,
                text="下载",
                style="Compact.TButton",
                command=lambda pid=pack_id: self._download_voice_pack(pid),
            )
            button.pack(side="right")
            self._voice_pack_status_labels[pack_id] = status
            self._voice_pack_buttons[pack_id] = button
        ttk.Separator(pack_card).pack(fill="x", pady=(2, 8))
        tk.Label(
            pack_card,
            text="导入本地音色包",
            bg="#f5f5f7",
            fg="#1d1d1f",
            font=("Microsoft YaHei UI", 9, "bold"),
            anchor="w",
        ).pack(fill="x")
        tk.Label(
            pack_card,
            text="支持 Kokoro 兼容 ZIP，导入前请确认音色包的许可证允许你的使用方式。",
            bg="#f5f5f7",
            fg="#6e6e73",
            font=("Microsoft YaHei UI", 8),
            anchor="w",
            justify="left",
            wraplength=245,
        ).pack(anchor="w", pady=(2, 6))
        self.voice_import_button = ttk.Button(
            pack_card,
            text="选择 ZIP 导入…",
            style="Compact.TButton",
            command=self._import_voice_pack,
        )
        self.voice_import_button.pack(anchor="w")
        self.voice_import_status = tk.Label(
            pack_card,
            text="",
            bg="#f5f5f7",
            fg="#6e6e73",
            font=("Microsoft YaHei UI", 8),
            anchor="w",
            justify="left",
            wraplength=245,
        )
        self.voice_import_status.pack(anchor="w", pady=(4, 0))
        tk.Label(
            pack_card,
            text="音色保存在项目 models/voices 目录，请保留对应 LICENSE 和来源信息。",
            bg="#f5f5f7",
            fg="#6e6e73",
            font=("Microsoft YaHei UI", 7),
            anchor="w",
            justify="left",
            wraplength=245,
        ).pack(anchor="w", pady=(6, 0))

        right = ttk.Frame(columns)
        right.grid(row=0, column=1, sticky="nsew")
        right.rowconfigure(1, weight=1)
        right.columnconfigure(0, weight=1)
        heading = ttk.Frame(right)
        heading.grid(row=0, column=0, sticky="ew", pady=(0, 8))
        ttk.Label(heading, text="选择译文音色", style="Title.TLabel").pack(
            side="left"
        )
        ttk.Label(
            heading,
            text="点击名称试听，确认后用于播报",
            style="Muted.TLabel",
        ).pack(side="left", padx=(10, 0), pady=(4, 0))

        grid_card = tk.Frame(
            right,
            bg="#fbfbfd",
            highlightthickness=1,
            highlightbackground="#e5e5ea",
        )
        grid_card.grid(row=1, column=0, sticky="nsew")
        grid_card.rowconfigure(0, weight=1)
        grid_card.columnconfigure(0, weight=1)
        self.voice_grid_canvas = tk.Canvas(
            grid_card,
            bg="#fbfbfd",
            highlightthickness=0,
            bd=0,
            width=420,
        )
        self.voice_grid_canvas.grid(
            row=0, column=0, sticky="nsew", padx=(8, 0), pady=8
        )
        grid_scroll = ttk.Scrollbar(
            grid_card,
            style="Modern.Vertical.TScrollbar",
            command=self.voice_grid_canvas.yview,
        )
        grid_scroll.grid(row=0, column=1, sticky="ns", padx=(0, 4), pady=8)
        self.voice_grid_canvas.configure(yscrollcommand=grid_scroll.set)
        self.voice_grid_frame = tk.Frame(
            self.voice_grid_canvas, bg="#fbfbfd"
        )
        self._voice_grid_window = self.voice_grid_canvas.create_window(
            (0, 0), window=self.voice_grid_frame, anchor="nw"
        )
        self.voice_grid_frame.bind(
            "<Configure>",
            lambda _event: self.voice_grid_canvas.configure(
                scrollregion=self.voice_grid_canvas.bbox("all")
            ),
        )
        self.voice_grid_canvas.bind(
            "<Configure>",
            lambda event: self.voice_grid_canvas.itemconfigure(
                self._voice_grid_window, width=event.width
            ),
        )
        for column in range(3):
            self.voice_grid_frame.columnconfigure(
                column, weight=1, uniform="voice"
            )
        for widget in (self.voice_grid_canvas, self.voice_grid_frame):
            widget.bind("<MouseWheel>", self._scroll_voice_grid, add="+")
            widget.bind("<Button-4>", self._scroll_voice_grid, add="+")
            widget.bind("<Button-5>", self._scroll_voice_grid, add="+")

        footer = ttk.Frame(right)
        footer.grid(row=2, column=0, sticky="ew", pady=(10, 0))
        self.voice_library_preview_status = ttk.Label(
            footer,
            text="点击音色名称可试听",
            style="Muted.TLabel",
        )
        self.voice_library_preview_status.pack(side="left")
        self.voice_library_confirm_button = RoundedButton(
            footer,
            "确认选择",
            self._confirm_library_voice,
            background=SURFACE,
            fill="#0071e3",
            hover_fill="#0077ed",
            pressed_fill="#0062c4",
            disabled_fill="#e5e5ea",
            foreground="#ffffff",
            disabled_foreground="#ffffff",
            height=40,
            font=("Microsoft YaHei UI", 10, "bold"),
        )
        self.voice_library_confirm_button.configure(width=118)
        self.voice_library_confirm_button.pack(side="right")

        self._voice_choices: list[tuple[str, str]] = []
        self._voice_id_to_label: dict[str, str] = {}
        self._voice_choice_buttons: dict[str, RoundedButton] = {}
        self._pending_voice_id: str | None = None
        self._refresh_voice_library_ui()

    def _show_settings_home(self) -> None:
        if hasattr(self, "help_page") and self.help_page.winfo_manager():
            self.help_page.pack_forget()
        if hasattr(self, "about_page") and self.about_page.winfo_manager():
            self.about_page.pack_forget()
        if hasattr(self, "settings_view"):
            if not self.settings_view.winfo_manager():
                self.settings_view.pack(fill="both", expand=True)

    def _refresh_voice_library_ui(self) -> None:
        from pipeline.voices import EXTRA_VOICE_PACKS, is_voice_pack_installed, list_imported_packs

        if not hasattr(self, "voice_library_page"):
            return
        busy = self._voice_pack_downloading is not None or self._voice_importing
        for pack_id, pack in EXTRA_VOICE_PACKS.items():
            installed = is_voice_pack_installed(pack)
            status = self._voice_pack_status_labels[pack_id]
            button = self._voice_pack_buttons[pack_id]
            if self._voice_pack_downloading == pack_id:
                button.configure(text="下载中...", state="disabled")
            else:
                status.configure(
                    text=(
                        "已安装"
                        if installed
                        else "未安装"
                    )
                )
                button.configure(
                    text="重新下载" if installed else "下载",
                    state="disabled" if busy else "normal",
                )
        imported_count = len(list_imported_packs())
        if self._voice_importing:
            self.voice_import_button.configure(state="disabled")
        else:
            self.voice_import_button.configure(
                state="disabled" if self._voice_pack_downloading else "normal"
            )
            self.voice_import_status.configure(
                text=(
                    f"已导入 {imported_count} 个本地音色包"
                    if imported_count
                    else "尚未导入本地音色包"
                )
            )

    def _download_voice_pack(self, pack_id: str) -> None:
        if self._voice_pack_downloading is not None or self._voice_importing:
            return
        self._voice_pack_downloading = pack_id
        self._voice_pack_status_labels[pack_id].configure(text="准备下载...")
        self._refresh_voice_library_ui()
        threading.Thread(
            target=self._run_voice_pack_download,
            args=(pack_id,),
            daemon=True,
        ).start()

    def _run_voice_pack_download(self, pack_id: str) -> None:
        try:
            from pipeline.voices import download_voice_pack

            download_voice_pack(
                pack_id,
                progress=lambda message: self.events.put(
                    ("voice_pack_progress", (pack_id, message))
                ),
            )
            self.events.put(("voice_pack_done", pack_id))
        except Exception as exc:
            self.events.put(("voice_pack_error", (pack_id, str(exc))))

    def _import_voice_pack(self) -> None:
        if self._voice_pack_downloading is not None or self._voice_importing:
            return
        path = filedialog.askopenfilename(
            parent=self.root,
            title="选择 Kokoro 兼容音色包",
            filetypes=[("ZIP 音色包", "*.zip"), ("所有文件", "*.*")],
        )
        if not path:
            return
        self._voice_importing = True
        self.voice_import_status.configure(text="正在导入...")
        self._refresh_voice_library_ui()
        threading.Thread(
            target=self._run_voice_pack_import,
            args=(Path(path),),
            daemon=True,
        ).start()

    def _run_voice_pack_import(self, zip_path: Path) -> None:
        try:
            from pipeline.voices import import_voice_pack

            pack_id = import_voice_pack(
                zip_path,
                progress=lambda message: self.events.put(
                    ("voice_import_progress", message)
                ),
            )
            self.events.put(("voice_import_done", pack_id))
        except Exception as exc:
            self.events.put(("voice_import_error", str(exc)))

    def _build_app_picker_page(self) -> None:
        shell = self.app_picker_shell = RoundedPanel(
            self.root,
            background=APP_BG,
            fill=SURFACE,
            outline=CARD_BORDER,
            radius=CARD_RADIUS,
            inset=6,
        )
        page = ttk.Frame(shell.body, padding=(22, 14))
        page.pack(fill="both", expand=True)
        header = ttk.Frame(page)
        header.pack(fill="x", pady=(0, 8))
        ttk.Label(header, text="选择应用", style="Title.TLabel").pack(
            side="left"
        )
        ttk.Button(
            header,
            text="返回实时翻译",
            style="Modern.TButton",
            command=self._show_realtime_page,
        ).pack(side="right")
        ttk.Button(
            header,
            text="刷新应用",
            style="Compact.TButton",
            command=self._refresh_sources,
        ).pack(side="right", padx=(0, 8))
        ttk.Label(
            page,
            text="选择后只采集该软件的声音；受 DRM、独占模式或反作弊保护的软件可能无法采集。",
            style="Muted.TLabel",
            wraplength=760,
        ).pack(anchor="w", pady=(0, 10))

        list_card = tk.Frame(
            page,
            bg="#fbfbfd",
            highlightthickness=1,
            highlightbackground="#e5e5ea",
        )
        list_card.pack(fill="both", expand=True)
        list_card.rowconfigure(0, weight=1)
        list_card.columnconfigure(0, weight=1)
        self.app_picker_canvas = tk.Canvas(
            list_card,
            bg="#fbfbfd",
            highlightthickness=0,
            bd=0,
        )
        self.app_picker_canvas.grid(
            row=0, column=0, sticky="nsew", padx=(10, 0), pady=10
        )
        scrollbar = ttk.Scrollbar(
            list_card,
            style="Modern.Vertical.TScrollbar",
            command=self.app_picker_canvas.yview,
        )
        scrollbar.grid(row=0, column=1, sticky="ns", padx=(0, 4), pady=10)
        self.app_picker_canvas.configure(yscrollcommand=scrollbar.set)
        self.app_picker_list = tk.Frame(
            self.app_picker_canvas, bg="#fbfbfd"
        )
        window_id = self.app_picker_canvas.create_window(
            (0, 0), window=self.app_picker_list, anchor="nw"
        )
        self.app_picker_list.bind(
            "<Configure>",
            lambda _event: self.app_picker_canvas.configure(
                scrollregion=self.app_picker_canvas.bbox("all")
            ),
        )
        self.app_picker_canvas.bind(
            "<Configure>",
            lambda event: self.app_picker_canvas.itemconfigure(
                window_id, width=event.width
            ),
        )
        for widget in (self.app_picker_canvas, self.app_picker_list):
            widget.bind("<MouseWheel>", self._scroll_app_picker, add="+")
            widget.bind("<Button-4>", self._scroll_app_picker, add="+")
            widget.bind("<Button-5>", self._scroll_app_picker, add="+")

    def _scroll_app_picker(self, event: tk.Event) -> str:
        if getattr(event, "num", None) == 4:
            steps = -1
        elif getattr(event, "num", None) == 5:
            steps = 1
        else:
            delta = getattr(event, "delta", 0)
            steps = -1 if delta > 0 else 1 if delta < 0 else 0
        if steps:
            self.app_picker_canvas.yview_scroll(steps, "units")
        return "break"

    def _get_app_icon(self, executable_path: str | None) -> tk.PhotoImage | None:
        if not executable_path or not Path(executable_path).is_file():
            return None
        if executable_path in self._icon_cache:
            return self._icon_cache[executable_path]
        from app.icons import extract_icon_png

        png = extract_icon_png(executable_path, 32)
        photo: tk.PhotoImage | None = None
        if png:
            try:
                photo = tk.PhotoImage(
                    data=base64.b64encode(png).decode("ascii")
                )
            except tk.TclError:
                photo = None
        self._icon_cache[executable_path] = photo
        return photo

    def _refresh_app_picker_ui(self) -> None:
        if not hasattr(self, "app_picker_list"):
            return
        for child in self.app_picker_list.winfo_children():
            child.destroy()
        self.app_picker_icons: list[tk.PhotoImage] = []
        sources = [
            source
            for source in getattr(self, "_discovered_sources", [])
            if source.kind == APPLICATION_KIND and source.pid is not None
        ]
        if not sources:
            tk.Label(
                self.app_picker_list,
                text="未发现正在使用音频的应用。\n请先启动一个播放声音的应用，再点击“刷新应用”。",
                bg="#fbfbfd",
                fg="#6e6e73",
                font=("Microsoft YaHei UI", 10),
                justify="left",
                anchor="w",
                padx=14,
                pady=18,
            ).pack(fill="x")
            return
        for source in sources:
            label = f"{source.label} (pid {source.pid})"
            selected = (
                self.source_mode_var.get() == "application"
                and self.source_var.get() == label
            )
            card_bg = "#e8f2fd" if selected else "#fbfbfd"
            card = tk.Frame(
                self.app_picker_list,
                bg=card_bg,
                highlightthickness=1,
                highlightbackground="#d6e7fb" if selected else "#e5e5ea",
                padx=12,
                pady=9,
                cursor="hand2",
            )
            card.pack(fill="x", pady=(0, 8))
            card.columnconfigure(1, weight=1)

            photo = self._get_app_icon(source.executable_path)
            if photo is not None:
                self.app_picker_icons.append(photo)
                icon_widget = tk.Label(
                    card, image=photo, bg=card_bg, cursor="hand2"
                )
            else:
                icon_widget = tk.Label(
                    card,
                    text=(source.label[:1] or "A").upper(),
                    bg="#dcecff" if not selected else "#0071e3",
                    fg="#0071e3" if not selected else "#ffffff",
                    font=("Microsoft YaHei UI", 14, "bold"),
                    width=2,
                    height=1,
                    cursor="hand2",
                )
            icon_widget.grid(row=0, column=0, rowspan=2, padx=(0, 12), pady=2)

            name_label = tk.Label(
                card,
                text=f"{source.label}  ·  {'正在发声' if source.active else '待机'}",
                bg=card_bg,
                fg="#1d1d1f",
                font=("Microsoft YaHei UI", 10, "bold"),
                anchor="w",
                cursor="hand2",
            )
            name_label.grid(row=0, column=1, sticky="ew")
            path_label = tk.Label(
                card,
                text=source.executable_path or "可执行文件路径未知",
                bg=card_bg,
                fg="#86868b",
                font=("Microsoft YaHei UI", 8),
                anchor="w",
                justify="left",
                wraplength=560,
                cursor="hand2",
            )
            path_label.grid(row=1, column=1, sticky="ew", pady=(2, 0))
            choose_button = ttk.Button(
                card,
                text="已选择" if selected else "选择",
                style="Compact.TButton",
                command=lambda item=source: self._select_app_source(item),
            )
            choose_button.grid(row=0, column=2, rowspan=2, padx=(12, 0))

            for widget in (card, icon_widget, name_label, path_label):
                widget.bind(
                    "<Button-1>",
                    lambda _event, item=source: self._select_app_source(item),
                    add="+",
                )
                widget.bind(
                    "<MouseWheel>", self._scroll_app_picker, add="+"
                )
                widget.bind(
                    "<Button-4>", self._scroll_app_picker, add="+"
                )
                widget.bind(
                    "<Button-5>", self._scroll_app_picker, add="+"
                )

    def _select_app_source(self, source: Any) -> None:
        label = f"{source.label} (pid {source.pid})"
        self.source_map[label] = (APPLICATION_KIND, source.pid)
        if label not in self._source_names:
            self._source_names.append(label)
        self.source_mode_var.set("application")
        self.source_var.set(label)
        self._on_source_mode_change()
        self._show_realtime_page()
        self._set_status(f"扬声器来源：{source.label}")

    def _build_conversation(self) -> None:
        area_shell = self.area_shell = RoundedPanel(
            self.root,
            background=APP_BG,
            fill=SURFACE,
            outline=CARD_BORDER,
            radius=19,
            inset=5,
        )
        area_shell.grid(
            row=1,
            column=2,
            sticky="nsew",
            padx=(0, 12),
            pady=(4, 12),
        )
        area = tk.Frame(area_shell.body, bg=SURFACE)
        area.pack(fill="both", expand=True)

        header = tk.Frame(area, bg=SURFACE)
        header.pack(fill="x", padx=15, pady=(12, 10))
        header_copy = tk.Frame(header, bg=SURFACE)
        header_copy.pack(side="left")
        tk.Label(
            header_copy,
            text="实时对话",
            bg=SURFACE,
            fg="#1d1d1f",
            font=(UI_FONT, 11, "bold"),
            anchor="w",
        ).pack(anchor="w")
        self.header_label = tk.Label(
            header_copy,
            text="英语 ↔ 中文 · 本地翻译",
            bg=SURFACE,
            fg=MUTED,
            font=(UI_FONT, 8),
            anchor="w",
        )
        self.header_label.pack(anchor="w", pady=(2, 0))
        self.dot_label = tk.Label(
            header,
            text="● 未开始",
            bg=SURFACE,
            fg="#8b8d94",
            font=(UI_FONT, 9, "bold"),
        )
        self.dot_label.pack(side="right")

        # The two voice lanes are the visual signature of the home screen.
        stage = RoundedPanel(
            area,
            background=SURFACE,
            fill="#17181b",
            outline="#17181b",
            radius=15,
            inset=6,
            height=108,
            fixed_body_height=96,
        )
        stage.pack(fill="x", padx=12, pady=(0, 10))
        lanes = tk.Frame(stage.body, bg="#17181b")
        lanes.pack(fill="both", expand=True, padx=6, pady=5)
        lanes.columnconfigure(0, weight=1, uniform="voice_lane")
        lanes.columnconfigure(1, weight=1, uniform="voice_lane")

        def build_lane(
            column: int,
            title: str,
            state_text: str,
        ) -> tuple[tk.Frame, tk.Label, tk.Canvas]:
            lane = tk.Frame(
                lanes,
                bg="#25262a",
                highlightbackground="#3a3c43",
                highlightthickness=1,
                padx=11,
                pady=8,
            )
            lane.grid(
                row=0,
                column=column,
                sticky="nsew",
                padx=(0, 4) if column == 0 else (4, 0),
            )
            lane.columnconfigure(0, weight=1)
            tk.Label(
                lane,
                text=title,
                bg="#25262a",
                fg="#ffffff",
                font=(UI_FONT, 8, "bold"),
                anchor="w",
            ).grid(row=0, column=0, sticky="w")
            state = tk.Label(
                lane,
                text=state_text,
                bg="#25262a",
                fg="#c4c7ce",
                font=(UI_FONT, 8),
                anchor="e",
            )
            state.grid(row=0, column=1, sticky="e")
            wave = tk.Canvas(
                lane,
                height=30,
                bg="#25262a",
                highlightthickness=0,
                bd=0,
            )
            wave.grid(row=1, column=0, columnspan=2, sticky="ew", pady=(5, 0))

            def draw_wave(_event: tk.Event | None = None) -> None:
                width = max(40, wave.winfo_width())
                wave.delete("all")
                heights = (8, 18, 11, 25, 16, 22, 10, 19, 27, 14, 20, 8)
                x = 2
                for index, height in enumerate(heights):
                    if x > width - 4:
                        break
                    color = "#69b7ff" if index in (1, 3, 6, 8) else "#979ba5"
                    wave.create_line(
                        x,
                        23 - height / 2,
                        x,
                        23 + height / 2,
                        fill=color,
                        width=3,
                        capstyle=tk.ROUND,
                    )
                    x += 7

            wave.bind("<Configure>", draw_wave, add="+")
            return lane, state, wave

        self.opponent_lane, self.opponent_lane_state, self.opponent_wave = (
            build_lane(0, "●  对方 · 游戏声音", "等待声音")
        )
        self.mine_lane, self.mine_lane_state, self.mine_wave = build_lane(
            1,
            "●  我方 · 麦克风",
            "按住说话",
        )

        footer = tk.Frame(
            area,
            bg=SURFACE_SOFT,
            highlightbackground="#ececf0",
            highlightthickness=1,
            padx=11,
            pady=8,
        )
        footer.pack(side="bottom", fill="x", padx=12, pady=(10, 10))
        footer_copy = tk.Frame(footer, bg=SURFACE_SOFT)
        footer_copy.pack(side="left", fill="x", expand=True)
        tk.Label(
            footer_copy,
            text="悬浮字幕在桌面等待",
            bg=SURFACE_SOFT,
            fg="#1d1d1f",
            font=(UI_FONT, 8, "bold"),
            anchor="w",
        ).pack(fill="x")
        tk.Label(
            footer_copy,
            text="置顶显示，不拦截游戏鼠标",
            bg=SURFACE_SOFT,
            fg=MUTED,
            font=(UI_FONT, 8),
            anchor="w",
        ).pack(fill="x")
        preview_button = RoundedButton(
            footer,
            "预览",
            self._preview_overlay,
            background=SURFACE_SOFT,
            fill=SURFACE,
            hover_fill=ACCENT_WASH,
            pressed_fill="#dbeaff",
            disabled_fill="#eceef1",
            foreground=ACCENT_TEXT,
            height=34,
            radius=10,
            font=(UI_FONT, 8, "bold"),
        )
        preview_button.configure(width=64)
        preview_button.pack(side="right", padx=(8, 0))

        text_frame = tk.Frame(area, bg=SURFACE)
        text_frame.pack(fill="both", expand=True, padx=(12, 8))
        text_frame.rowconfigure(0, weight=1)
        text_frame.columnconfigure(0, weight=1)
        self.chat = tk.Text(
            text_frame,
            bg=SURFACE,
            fg="#1d1d1f",
            relief="flat",
            wrap="word",
            state="disabled",
            font=(UI_FONT, 10),
            padx=10,
            pady=8,
            spacing1=2,
            spacing3=4,
            bd=0,
            highlightthickness=0,
            selectbackground=ACCENT_WASH,
            selectforeground="#1d1d1f",
        )
        self.chat.grid(row=0, column=0, sticky="nsew")
        self.chat.tag_configure(
            "time",
            foreground="#6f7077",
            font=(UI_FONT, 8, "bold"),
            spacing1=10,
        )
        self.chat.tag_configure(
            "speaker_self",
            foreground=ACCENT_TEXT,
            font=(UI_FONT, 8, "bold"),
            spacing1=10,
        )
        self.chat.tag_configure(
            "speaker_opponent",
            foreground="#1f7a48",
            font=(UI_FONT, 8, "bold"),
            spacing1=10,
        )
        self.chat.tag_configure(
            "original",
            foreground=MUTED,
            font=(UI_FONT, 9),
            lmargin1=2,
            lmargin2=2,
        )
        self.chat.tag_configure(
            "translated",
            foreground="#1d1d1f",
            font=(UI_FONT, 11, "bold"),
            lmargin1=2,
            lmargin2=2,
            spacing3=8,
        )
        self.chat.tag_configure(
            "system",
            foreground="#6f7077",
            font=(UI_FONT, 9),
            spacing1=12,
            spacing3=12,
        )
        scrollbar = ttk.Scrollbar(text_frame, style="Modern.Vertical.TScrollbar", command=self.chat.yview)
        self.chat.configure(yscrollcommand=scrollbar.set)
        scrollbar.grid(row=0, column=1, sticky="ns")
        self._append_system("翻译会话尚未开始")
        self._append_system("开始后，对方与我方的原文、译文会按时间出现在这里。")
        self._subtitle_flash_index = 0

    def _build_history_page(self) -> None:
        shell = self.history_shell = RoundedPanel(
            self.root,
            background=APP_BG,
            fill=SURFACE,
            outline=CARD_BORDER,
            radius=CARD_RADIUS,
            inset=6,
        )
        body = ttk.Frame(shell.body, padding=(18, 12))
        body.pack(fill="both", expand=True)

        header = ttk.Frame(body)
        header.pack(fill="x", pady=(0, 12))
        self.history_count_label = ttk.Label(header, text="", style="Muted.TLabel")
        self.history_count_label.pack(side="left", pady=(4, 0))

        content = ttk.Frame(body)
        content.pack(fill="both", expand=True)
        content.rowconfigure(0, weight=1)
        content.columnconfigure(0, weight=0, minsize=290)
        content.columnconfigure(1, weight=1)

        list_card = tk.Frame(
            content,
            bg="#fbfbfd",
            highlightthickness=1,
            highlightbackground="#e5e5ea",
        )
        list_card.grid(row=0, column=0, sticky="nsew", padx=(0, 12))
        list_card.rowconfigure(0, weight=1)
        list_card.columnconfigure(0, weight=1)
        self.history_list_canvas = tk.Canvas(
            list_card,
            bg="#fbfbfd",
            highlightthickness=0,
            bd=0,
            width=260,
        )
        self.history_list_canvas.grid(
            row=0, column=0, sticky="nsew", padx=(7, 0), pady=7
        )
        scrollbar = ttk.Scrollbar(
            list_card,
            style="Modern.Vertical.TScrollbar",
            command=self.history_list_canvas.yview,
        )
        scrollbar.grid(row=0, column=1, sticky="ns", padx=(0, 3), pady=7)
        self.history_list_canvas.configure(yscrollcommand=scrollbar.set)
        self.history_list_frame = tk.Frame(self.history_list_canvas, bg="#fbfbfd")
        self._history_list_window = self.history_list_canvas.create_window(
            (0, 0), window=self.history_list_frame, anchor="nw"
        )
        self.history_list_frame.bind(
            "<Configure>",
            lambda _event: self.history_list_canvas.configure(
                scrollregion=self.history_list_canvas.bbox("all")
            ),
        )
        self.history_list_canvas.bind(
            "<Configure>",
            lambda event: self.history_list_canvas.itemconfigure(
                self._history_list_window, width=event.width
            ),
        )
        for widget in (self.history_list_canvas, self.history_list_frame):
            widget.bind("<MouseWheel>", self._scroll_history_list, add="+")
            widget.bind("<Button-4>", self._scroll_history_list, add="+")
            widget.bind("<Button-5>", self._scroll_history_list, add="+")

        detail_card = tk.Frame(
            content,
            bg="#fbfbfd",
            highlightthickness=1,
            highlightbackground="#e5e5ea",
        )
        detail_card.grid(row=0, column=1, sticky="nsew")
        detail_card.rowconfigure(2, weight=1)
        detail_card.columnconfigure(0, weight=1)
        self.history_detail_title = tk.Label(
            detail_card,
            text="暂无历史记录",
            bg="#fbfbfd",
            fg="#1d1d1f",
            font=("Microsoft YaHei UI", 12, "bold"),
            anchor="w",
        )
        self.history_detail_title.grid(
            row=0, column=0, sticky="ew", padx=16, pady=(14, 2)
        )
        self.history_detail_meta = tk.Label(
            detail_card,
            text="",
            bg="#fbfbfd",
            fg="#6e6e73",
            font=("Microsoft YaHei UI", 9),
            anchor="w",
            justify="left",
            wraplength=620,
        )
        self.history_detail_meta.grid(
            row=1, column=0, sticky="ew", padx=16, pady=(0, 8)
        )
        text_frame = tk.Frame(detail_card, bg="#fbfbfd")
        text_frame.grid(
            row=2, column=0, sticky="nsew", padx=(12, 6), pady=(0, 10)
        )
        text_frame.rowconfigure(0, weight=1)
        text_frame.columnconfigure(0, weight=1)
        self.history_detail_text = tk.Text(
            text_frame,
            bg="#fbfbfd",
            fg="#1d1d1f",
            relief="flat",
            wrap="word",
            state="disabled",
            font=("Microsoft YaHei UI", 10),
            padx=6,
            pady=4,
        )
        self.history_detail_text.grid(row=0, column=0, sticky="nsew")
        detail_scroll = ttk.Scrollbar(
            text_frame,
            style="Modern.Vertical.TScrollbar",
            command=self.history_detail_text.yview,
        )
        self.history_detail_text.configure(yscrollcommand=detail_scroll.set)
        detail_scroll.grid(row=0, column=1, sticky="ns")
        self.history_detail_text.tag_configure(
            "meta", foreground="#6e6e73", font=("Microsoft YaHei UI", 9)
        )
        self.history_detail_text.tag_configure(
            "original", foreground="#424245", font=("Microsoft YaHei UI", 10)
        )
        self.history_detail_text.tag_configure(
            "translated",
            foreground="#1d1d1f",
            font=("Microsoft YaHei UI", 11, "bold"),
        )
        self.history_detail_text.tag_configure(
            "empty", foreground="#86868b", font=("Microsoft YaHei UI", 10)
        )

        self._history_sessions: list[dict[str, Any]] = []
        self._history_buttons: dict[str, tk.Button] = {}
        self._selected_history_id: str | None = None
        self._refresh_history_ui()

    def _show_main_shell(self, name: str) -> None:
        menu = getattr(self, "mic_menu", None)
        if menu is not None and menu.winfo_exists():
            self._close_mic_menu(menu)
        for shell in (
            self.panel_shell,
            self.area_shell,
            self.history_shell,
            self.voice_library_shell,
            self.app_picker_shell,
        ):
            if shell.winfo_manager():
                shell.grid_remove()
        if name == "realtime":
            self.panel_shell.grid(
                row=1,
                column=1,
                sticky="nsew",
                padx=(8, 8),
                pady=(4, 12),
            )
            self.area_shell.grid(
                row=1,
                column=2,
                sticky="nsew",
                padx=(0, 12),
                pady=(4, 12),
            )
        elif name == "history":
            self.history_shell.grid(
                row=1,
                column=1,
                columnspan=2,
                sticky="nsew",
                padx=(8, 12),
                pady=(4, 12),
            )
        elif name == "voice_library":
            self.voice_library_shell.grid(
                row=1,
                column=1,
                columnspan=2,
                sticky="nsew",
                padx=(8, 12),
                pady=(4, 12),
            )
        elif name == "app_picker":
            self.app_picker_shell.grid(
                row=1,
                column=1,
                columnspan=2,
                sticky="nsew",
                padx=(8, 12),
                pady=(4, 12),
            )
        if hasattr(self, "start_button"):
            if name == "realtime":
                self.start_button.pack(side="left")
            else:
                self.start_button.pack_forget()

    def _show_app_picker_page(self) -> None:
        self._show_main_shell("app_picker")
        self._set_active_nav("实时翻译")
        self._refresh_app_picker_ui()

    def _open_app_picker_page(self) -> None:
        if self.running:
            self._set_status("会话进行中无法更改音频来源")
            return
        self._refresh_sources()
        self._show_app_picker_page()

    def _set_active_nav(self, label: str) -> None:
        page_copy = {
            "实时翻译": (
                "实时翻译",
                "对话、声音与字幕都可以在这一页完成设置",
            ),
            "音色库": ("音色库", "试听本地音色，再把它用于我方播报"),
            "历史记录": ("历史记录", "会按每次开始到停止保存一条本地记录"),
        }
        if hasattr(self, "top_title_label") and label in page_copy:
            title, subtitle = page_copy[label]
            self.top_title_label.configure(text=title)
            self.top_subtitle_label.configure(text=subtitle)
        for name, button in getattr(self, "_nav_buttons", {}).items():
            active = name == label
            bg = ACCENT_WASH if active else SURFACE
            fg = ACCENT_TEXT if active else MUTED
            button._nav_base_bg = bg
            button.configure(
                bg=bg,
                fg=fg,
                font=(UI_FONT, 10, "bold" if active else "normal"),
            )

    def _show_realtime_page(self) -> None:
        self._stop_voice_preview()
        self._show_main_shell("realtime")
        self._set_active_nav("实时翻译")

    def _show_history_page(self) -> None:
        self._stop_voice_preview()
        self._show_main_shell("history")
        self._set_active_nav("历史记录")
        self._refresh_history_ui()

    def _show_voice_library_page(self) -> None:
        self._pending_voice_id = self._voice_ids.get("unified")
        self._show_main_shell("voice_library")
        self._set_active_nav("音色库")
        self._refresh_voice_library_ui()
        self._update_voice_selection_ui()

    def _scroll_history_list(self, event: tk.Event) -> str:
        if getattr(event, "num", None) == 4:
            steps = -1
        elif getattr(event, "num", None) == 5:
            steps = 1
        else:
            delta = getattr(event, "delta", 0)
            steps = -1 if delta > 0 else 1 if delta < 0 else 0
        if steps:
            self.history_list_canvas.yview_scroll(steps, "units")
        return "break"

    def _refresh_history_ui(self) -> None:
        if not hasattr(self, "history_list_frame"):
            return
        sessions = self.history_store.list_sessions()
        self._history_sessions = list(reversed(sessions))
        for child in self.history_list_frame.winfo_children():
            child.destroy()
        self._history_buttons.clear()
        count = len(self._history_sessions)
        self.history_count_label.configure(
            text=f"共 {count} 次会话" if count else ""
        )
        if not self._history_sessions:
            self._selected_history_id = None
            self.history_detail_title.configure(text="暂无历史记录")
            self.history_detail_meta.configure(text="")
            self.history_detail_text.configure(state="normal")
            self.history_detail_text.delete("1.0", "end")
            self.history_detail_text.insert(
                "end",
                "开始翻译后，每次从开始到停止会记录为一次会话。\n"
                "这里会保存每次会话中的原文和译文。\n",
                "empty",
            )
            self.history_detail_text.configure(state="disabled")
            return
        session_ids = {str(session.get("id")) for session in self._history_sessions}
        if self._selected_history_id not in session_ids:
            self._selected_history_id = str(self._history_sessions[0].get("id"))
        for session in self._history_sessions:
            session_id = str(session.get("id"))
            button = tk.Button(
                self.history_list_frame,
                text=self._history_row_text(session),
                anchor="w",
                justify="left",
                relief="flat",
                bd=0,
                padx=10,
                pady=8,
                font=("Microsoft YaHei UI", 9),
                command=lambda sid=session_id: self._select_history_session(sid),
            )
            button.pack(fill="x", pady=(0, 5))
            button.bind("<MouseWheel>", self._scroll_history_list, add="+")
            button.bind("<Button-4>", self._scroll_history_list, add="+")
            button.bind("<Button-5>", self._scroll_history_list, add="+")
            self._history_buttons[session_id] = button
        self._select_history_session(self._selected_history_id)

    @staticmethod
    def _parse_history_datetime(value: Any) -> datetime | None:
        if not isinstance(value, str):
            return None
        try:
            return datetime.fromisoformat(value)
        except ValueError:
            return None

    def _history_row_text(self, session: dict[str, Any]) -> str:
        started = self._parse_history_datetime(session.get("started_at"))
        date_text = started.strftime("%m月%d日 %H:%M") if started else "时间未知"
        my_language = LANGUAGE_NAMES.get(
            str(session.get("my_language")), str(session.get("my_language", "--"))
        )
        other_language = LANGUAGE_NAMES.get(
            str(session.get("other_language")),
            str(session.get("other_language", "--")),
        )
        entries = session.get("entries")
        entry_count = len(entries) if isinstance(entries, list) else 0
        return (
            f"{date_text}\n"
            f"{my_language} ↔ {other_language} · {entry_count} 条翻译"
        )

    def _select_history_session(self, session_id: str | None) -> None:
        if session_id is None:
            return
        selected = next(
            (
                session
                for session in self._history_sessions
                if str(session.get("id")) == session_id
            ),
            None,
        )
        if selected is None:
            return
        self._selected_history_id = session_id
        for sid, button in self._history_buttons.items():
            active = sid == session_id
            button.configure(
                bg="#e8f2fd" if active else "#ffffff",
                fg="#0071e3" if active else "#3a3a3c",
                activebackground="#dcecff" if active else "#f2f7fe",
                activeforeground="#0071e3" if active else "#3a3a3c",
                font=("Microsoft YaHei UI", 9, "bold" if active else "normal"),
            )

        started_at = self._parse_history_datetime(selected.get("started_at"))
        ended_at = self._parse_history_datetime(selected.get("ended_at"))
        title = (
            started_at.strftime("%Y年%m月%d日 %H:%M")
            if started_at
            else "历史会话"
        )
        self.history_detail_title.configure(text=title)
        my_language = LANGUAGE_NAMES.get(
            str(selected.get("my_language")),
            str(selected.get("my_language", "--")),
        )
        other_language = LANGUAGE_NAMES.get(
            str(selected.get("other_language")),
            str(selected.get("other_language", "--")),
        )
        entries = selected.get("entries")
        entries = entries if isinstance(entries, list) else []
        meta_parts = [f"{my_language} ↔ {other_language}"]
        if started_at and ended_at:
            duration = max(0, int((ended_at - started_at).total_seconds()))
            meta_parts.append(f"{duration // 60} 分 {duration % 60} 秒")
            meta_parts.append(f"结束于 {ended_at.strftime('%H:%M:%S')}")
        meta_parts.append(f"{len(entries)} 条翻译")
        self.history_detail_meta.configure(text=" · ".join(meta_parts))

        self.history_detail_text.configure(state="normal")
        self.history_detail_text.delete("1.0", "end")
        if not entries:
            self.history_detail_text.insert(
                "end", "本次会话没有识别到翻译内容。\n", "empty"
            )
        else:
            for entry in entries:
                if not isinstance(entry, dict):
                    continue
                speaker = "我方" if entry.get("speaker") == "self" else "对方"
                try:
                    elapsed = max(0.0, float(entry.get("session_time", 0.0)))
                except (TypeError, ValueError):
                    elapsed = 0.0
                source_language = LANGUAGE_NAMES.get(
                    str(entry.get("source_language")),
                    str(entry.get("source_language", "--")),
                )
                target_language = LANGUAGE_NAMES.get(
                    str(entry.get("target_language")),
                    str(entry.get("target_language", "--")),
                )
                self.history_detail_text.insert(
                    "end",
                    f"[{speaker} · {int(elapsed) // 60:02d}:{int(elapsed) % 60:02d}"
                    f" · {source_language} → {target_language}]\n",
                    "meta",
                )
                self.history_detail_text.insert(
                    "end", f"原文  {entry.get('original', '')}\n", "original"
                )
                self.history_detail_text.insert(
                    "end", f"译文  {entry.get('translated', '')}\n\n", "translated"
                )
        self.history_detail_text.configure(state="disabled")
        self.history_detail_text.yview_moveto(0.0)

    # ---------- actions ----------

    def _update_header(self) -> None:
        left = self.other_lang_var.get()
        right = self.my_lang_var.get()
        text = f"{left} ↔ {right}"
        if text == self._header_text or not hasattr(self, "header_label"):
            return
        self._header_text = text
        self.header_label.configure(text=text)
        self._tween(
            "language_header",
            340,
            lambda value: self.header_label.configure(
                fg=_mix_color(ACCENT, "#1d1d1f", value),
                bg=_mix_color("#e8f2fd", SURFACE, value),
            ),
            easing=_ease_out_cubic,
        )

    def _set_status(self, text: str) -> None:
        if self.status_label.cget("text") == text:
            return
        self._ui_status_serial += 1
        self.status_label.configure(text=text)
        target = "#dc2626" if ("错误" in text or "失败" in text) else "#6e6e73"
        start = ACCENT if target != "#dc2626" else "#ef4444"
        self._tween(
            "status_color",
            260,
            lambda value: self.status_label.configure(
                fg=_mix_color(start, target, value)
            ),
            easing=_ease_out_cubic,
        )

    def _stop_listening_pulse(self) -> None:
        if self._listening_pulse_job is not None:
            try:
                self.root.after_cancel(self._listening_pulse_job)
            except tk.TclError:
                pass
            self._listening_pulse_job = None

    def _start_listening_pulse(self) -> None:
        self._stop_listening_pulse()
        started_at = time.monotonic()

        def tick() -> None:
            if not self.running or self.paused:
                self._listening_pulse_job = None
                return
            phase = (math.sin((time.monotonic() - started_at) * 3.8) + 1) / 2
            self.dot_label.configure(fg=_mix_color("#0071e3", "#93c5fd", phase))
            self._listening_pulse_job = self.root.after(50, tick)

        tick()

    def _set_running_state(self, running: bool) -> None:
        self.running = running
        self.start_button.configure(state="disabled" if running else "normal")
        self.start_button.configure(
            text="●  翻译中" if running else "▶  开始翻译"
        )
        self.pause_button.configure(state="normal" if running else "disabled")
        self.stop_button.configure(state="normal" if running else "disabled")
        if hasattr(self, "home_session_controls"):
            if running:
                self.pause_button.grid()
                self.stop_button.grid()
            else:
                self.pause_button.grid_remove()
                self.stop_button.grid_remove()
        if not running:
            self._on_source_mode_change()
        else:
            self._refresh_source_mode_buttons()
        if running:
            self.paused = False
            self.dot_label.configure(text="● 监听中", fg=ACCENT)
            if hasattr(self, "opponent_lane_state"):
                self.opponent_lane_state.configure(text="正在收音", fg="#69b7ff")
            if hasattr(self, "mine_lane_state"):
                self.mine_lane_state.configure(
                    text=(
                        f"按住 {self.ptt_key_name}"
                        if self._ptt_mode and self.ptt_key_name
                        else "等待语音"
                    ),
                    fg="#c4c7ce",
                )
            self._start_listening_pulse()
        else:
            self.paused = False
            self._stop_listening_pulse()
            self.dot_label.configure(text="● 未开始")
            if hasattr(self, "opponent_lane_state"):
                self.opponent_lane_state.configure(text="等待声音", fg="#c4c7ce")
            if hasattr(self, "mine_lane_state"):
                self.mine_lane_state.configure(text="等待语音", fg="#c4c7ce")
            self._tween(
                "dot_color",
                220,
                lambda value: self.dot_label.configure(
                    fg=_mix_color(ACCENT, "#86868b", value)
                ),
                easing=_ease_out_cubic,
            )

    def _on_source_mode_change(self) -> None:
        if not self.running:
            if self.source_mode_var.get() == "application":
                if self.source_map.get(self.source_var.get(), (None, None))[0] != APPLICATION_KIND:
                    self.source_var.set("请选择应用")
            else:
                self.source_var.set("全部声音（系统默认输出）")
        self._refresh_source_mode_buttons()
        self._refresh_source_summary()

    def _refresh_source_mode_buttons(self) -> None:
        if not hasattr(self, "system_source_button"):
            return
        mode = self.source_mode_var.get()
        buttons = (
            (self.system_source_button, mode == "system"),
            (self.application_source_button, mode == "application"),
        )
        for button, active in buttons:
            if active:
                button.set_palette(
                    fill="#0071e3",
                    hover_fill="#0077ed",
                    pressed_fill="#0062c4",
                    foreground="#ffffff",
                )
            else:
                button.set_palette(
                    fill="#f2f2f7",
                    hover_fill="#e8e8ed",
                    pressed_fill="#e5e9f0",
                    foreground="#1d1d1f",
                )
            button.configure(state="disabled" if self.running else "normal")

    def _refresh_source_summary(self) -> None:
        if not hasattr(self, "source_summary_label"):
            return
        if self.source_mode_var.get() == "system":
            text = "全部声音（系统默认输出）"
        else:
            label = self.source_var.get()
            if self.source_map.get(label, (None, None))[0] == APPLICATION_KIND:
                display = (
                    label.rsplit(" (pid ", 1)[0]
                    if " (pid " in label
                    else label
                )
                text = f"当前应用：{display}"
            else:
                text = "尚未选择应用，点击“选择应用”从电脑中选择"
        self.source_summary_label.configure(text=text)

    def _select_system_source(self) -> None:
        if self.running:
            return
        self.source_mode_var.set("system")
        self.source_var.set("全部声音（系统默认输出）")
        self._on_source_mode_change()
        self._set_status("扬声器来源：整机音频")

    def _refresh_sources(self) -> None:
        self.source_map = {"全部声音（系统默认输出）": (SYSTEM_KIND, None)}
        names = ["全部声音（系统默认输出）"]
        discovered: list[Any] = []
        try:
            discovered = list(discover_sources())
            for source in discovered:
                if source.kind == SYSTEM_KIND or source.pid is None:
                    continue
                label = f"{source.label} (pid {source.pid})"
                self.source_map[label] = (APPLICATION_KIND, source.pid)
                names.append(label)
        except Exception as exc:
            self._set_status(f"列举软件失败: {exc}")
        self._discovered_sources = discovered
        self._source_names = names
        self._on_source_mode_change()
        self._refresh_app_picker_ui()

    def _refresh_microphones(self) -> None:
        self.mic_map = {"系统默认麦克风": None}
        names = ["系统默认麦克风"]
        try:
            import pyaudiowpatch as pyaudio
            with pyaudio.PyAudio() as audio:
                for device in enumerate_devices(audio):
                    if device.max_input_channels < 1 or device.is_loopback:
                        continue
                    label = f"{device.name} (设备 {device.index})"
                    self.mic_map[label] = device.index
                    names.append(label)
        except Exception as exc:
            self._set_status(f"列举麦克风失败: {exc}")
        self.mic_combo.configure(values=names)
        saved_mic = str(self.user_settings.get("mic_source") or "").strip()
        if saved_mic in names:
            self.mic_source_var.set(saved_mic)
        elif self.mic_source_var.get() not in names:
            self.mic_source_var.set(names[0])

    def _refresh_output_devices(self) -> None:
        self.output_device_map = {"系统默认输出设备": None}
        output_names = ["系统默认输出设备"]
        self.virtual_output_map = {"未选择": None}
        self.virtual_input_map = {}
        virtual_names = ["未选择"]
        try:
            import pyaudiowpatch as pyaudio
            from virtual_audio.routing import (
                find_matching_input,
                is_virtual_device,
                normalize_virtual_output_label,
                virtual_device_priority,
            )

            with pyaudio.PyAudio() as audio:
                all_devices = list(enumerate_devices(audio))
            outputs = [
                device
                for device in all_devices
                if device.max_output_channels > 0 and not device.is_loopback
            ]
            wasapi_devices = [
                device for device in outputs if "wasapi" in device.host_api.lower()
            ]
            for device in wasapi_devices or outputs:
                label = f"{device.name} (设备 {device.index})"
                self.output_device_map[label] = device.index
                output_names.append(label)
                self.virtual_output_map[label] = device.index
                virtual_names.append(label)
                matched = find_matching_input(device, all_devices)
                self.virtual_input_map[label] = (
                    f"{matched.name} (设备 {matched.index})" if matched else ""
                )
            preferred = sorted(
                (
                    label
                    for label in virtual_names[1:]
                    if is_virtual_device(label)
                ),
                key=virtual_device_priority,
            )
            self._virtual_output_default = (
                preferred[0] if preferred else "未选择"
            )
        except Exception as exc:
            self._set_status(f"列举输出设备失败: {exc}")
            self._virtual_output_default = "未选择"
        self.output_combo.configure(values=output_names)
        saved_output = str(self.user_settings.get("output_device") or "").strip()
        if saved_output in output_names:
            self.output_device_var.set(saved_output)
        elif self.output_device_var.get() not in output_names:
            self.output_device_var.set(output_names[0])
        self.virtual_output_combo.configure(values=virtual_names)
        saved_virtual = str(
            self.user_settings.get("virtual_output_device") or ""
        ).strip()
        normalized_virtual = normalize_virtual_output_label(
            saved_virtual, virtual_names
        )
        if normalized_virtual != saved_virtual:
            saved_virtual = normalized_virtual
            self.user_settings["virtual_output_device"] = saved_virtual
        current_virtual = self.virtual_output_var.get()
        if saved_virtual in virtual_names:
            self.virtual_output_var.set(saved_virtual)
        elif current_virtual not in virtual_names or (
            current_virtual == "未选择" and self._virtual_output_default != "未选择"
        ):
            self.virtual_output_var.set(self._virtual_output_default)
        self._update_virtual_output_hint()
        self._refresh_virtual_device_help()
        if not self._ptt_initialized:
            self._ptt_initialized = True
            self.self_tts_var.set(
                bool(self.ptt_key_vk)
                and self.virtual_output_map.get(self.virtual_output_var.get())
                is not None
            )
        self._devices_ready = True

    def _on_output_device_changed(self) -> None:
        self._remember_device_settings()
        if self.speech_service is not None:
            self.speech_service.set_output_device(
                self.output_device_map.get(self.output_device_var.get())
            )

    def _on_virtual_output_changed(self) -> None:
        self._remember_device_settings()
        self._update_virtual_output_hint()
        if self.self_speech_service is not None:
            self.self_speech_service.set_output_device(
                self.virtual_output_map.get(self.virtual_output_var.get())
            )

    def _update_virtual_output_hint(self) -> None:
        matched = self.virtual_input_map.get(self.virtual_output_var.get(), "")
        selected = self.virtual_output_var.get()
        if matched:
            text = f"对应输入设备：{matched}。请在游戏或语音软件中把它选为麦克风。"
        else:
            text = "在游戏或语音软件中选择与该虚拟音频设备配套的麦克风输入。"
        if selected != "未选择":
            from virtual_audio.routing import is_virtual_device

            if not is_virtual_device(selected):
                text += (
                    " 当前不是推荐的 VB-CABLE / VoiceMeeter，"
                    "请确认游戏或语音软件已选中上面的输入设备。"
                )
        self.virtual_input_hint.configure(text=text)

    def _remember_device_settings(self) -> None:
        if not self._devices_ready:
            return
        values = {
            "mic_source": self.mic_source_var.get(),
            "output_device": self.output_device_var.get(),
            "virtual_output_device": self.virtual_output_var.get(),
        }
        if any(self.user_settings.get(key) != value for key, value in values.items()):
            self.user_settings.update(values)
            self._save_user_settings()

    def _test_virtual_output(self) -> None:
        if self.running:
            self._set_status("请先停止会话再测试我方播报")
            return
        device_index = self.virtual_output_map.get(self.virtual_output_var.get())
        if device_index is None:
            self.virtual_test_status_label.configure(
                text="请先选择“虚拟麦克风输出设备（我方播报）”。"
            )
            return
        label = self.virtual_output_var.get()
        self.virtual_test_button.configure(state="disabled", text="测试中…")
        self.virtual_test_status_label.configure(
            text=f"正在通过 {label} 播放英文测试语音…"
        )
        voice_id = self._voice_id_for_language("en")
        threading.Thread(
            target=self._run_virtual_output_test,
            args=(device_index, voice_id),
            daemon=True,
        ).start()

    def _run_virtual_output_test(
        self, device_index: int | None, voice_id: str
    ) -> None:
        from audio.playback import AudioOutputPlayer
        from pipeline.tts import DEFAULT_TEMP_DIR

        wav_path = DEFAULT_TEMP_DIR / f"virtual-test-{uuid.uuid4().hex}.wav"
        player: AudioOutputPlayer | None = None
        try:
            synthesizer = self._get_voice_synthesizer()
            synthesizer.synthesize(
                "Hello. This is LingYi. Can you hear me?",
                "en",
                wav_path,
                voice_id,
            )
            player = AudioOutputPlayer()
            player.play_wav(wav_path, device_index=device_index)
            self.events.put(("virtual_test_done", (True, "")))
        except Exception as exc:
            self.events.put(("virtual_test_done", (False, str(exc))))
        finally:
            if player is not None:
                player.close()
            try:
                wav_path.unlink(missing_ok=True)
            except OSError:
                pass

    def _refresh_voice_options(self) -> None:
        from pipeline.voices import (
            AUTO_VOICE,
            available_unified_voice_choices,
            is_pack_installed,
        )

        voice_dir = MODEL_ROOT / "kokoro-v1_1"
        choices = available_unified_voice_choices(voice_dir)
        label_to_id = {label: voice_id for voice_id, label in choices}
        id_to_label = {voice_id: label for voice_id, label in choices}
        self._voice_choices = choices
        self._voice_id_to_label = id_to_label
        self._voice_label_maps["unified"] = label_to_id
        current = self._voice_ids.get("unified")
        if current not in id_to_label:
            current = (
                AUTO_VOICE
                if is_pack_installed(voice_dir)
                else "sapi"
            )
            if current not in id_to_label:
                current = "sapi"
        self._voice_ids["unified"] = current
        if self._pending_voice_id not in id_to_label:
            self._pending_voice_id = current
        self._render_voice_choices()
        self._update_voice_selection_ui()

    def _render_voice_choices(self) -> None:
        if not hasattr(self, "voice_grid_frame"):
            return
        for child in self.voice_grid_frame.winfo_children():
            child.destroy()
        self._voice_choice_buttons.clear()
        columns = 3
        for index, (voice_id, label) in enumerate(self._voice_choices):
            row, column = divmod(index, columns)
            font_size = 9 if len(label) <= 16 else 8
            button = RoundedButton(
                self.voice_grid_frame,
                label,
                lambda selected=voice_id: self._select_library_voice(selected),
                background="#fbfbfd",
                fill="#f5f5f7",
                hover_fill="#e8f2fd",
                pressed_fill="#dcecff",
                disabled_fill="#f2f2f7",
                foreground="#3a3a3c",
                radius=12,
                height=46,
                font=("Microsoft YaHei UI", font_size),
            )
            button.configure(width=150)
            button.grid(
                row=row, column=column, sticky="ew", padx=5, pady=5
            )
            button.bind("<MouseWheel>", self._scroll_voice_grid, add="+")
            button.bind("<Button-4>", self._scroll_voice_grid, add="+")
            button.bind("<Button-5>", self._scroll_voice_grid, add="+")
            self._voice_choice_buttons[voice_id] = button

    def _update_voice_selection_ui(self) -> None:
        pending = self._pending_voice_id
        for voice_id, button in self._voice_choice_buttons.items():
            selected = voice_id == pending
            if selected:
                button.set_palette(
                    fill="#0071e3",
                    hover_fill="#0077ed",
                    pressed_fill="#0062c4",
                    foreground="#ffffff",
                )
            else:
                button.set_palette(
                    fill="#f5f5f7",
                    hover_fill="#e8f2fd",
                    pressed_fill="#dcecff",
                    foreground="#3a3a3c",
                )
        applied = self._voice_ids.get("unified")
        applied_label = self._voice_id_to_label.get(
            applied, "系统语音（按语言自动）"
        )
        if hasattr(self, "voice_applied_label"):
            self.voice_applied_label.configure(
                text=applied_label
            )
        if hasattr(self, "home_voice_summary_label"):
            self.home_voice_summary_label.configure(
                text=f"≋  {applied_label} · 本地播报"
            )
        if hasattr(self, "voice_library_preview_status"):
            if pending is not None and pending != applied:
                self._set_preview_button_text(
                    f"已选择：{self._voice_id_to_label.get(pending, pending)}（未确认）"
                )
            else:
                self._set_preview_button_text("点击音色名称可试听")

    def _scroll_voice_grid(self, event: tk.Event) -> str:
        if getattr(event, "num", None) == 4:
            steps = -1
        elif getattr(event, "num", None) == 5:
            steps = 1
        else:
            delta = getattr(event, "delta", 0)
            steps = -1 if delta > 0 else 1 if delta < 0 else 0
        if steps:
            self.voice_grid_canvas.yview_scroll(steps, "units")
        return "break"

    def _select_library_voice(self, voice_id: str) -> None:
        if voice_id not in self._voice_id_to_label:
            return
        self._pending_voice_id = voice_id
        self._update_voice_selection_ui()
        self._preview_voice(voice_id)

    def _confirm_library_voice(self) -> None:
        pending = self._pending_voice_id
        if pending not in self._voice_id_to_label:
            return
        self._voice_ids["unified"] = pending
        self._update_voice_selection_ui()
        label = self._voice_id_to_label[pending]
        self._set_status(f"已选择译文音色: {label}")
        self._set_preview_button_text(
            f"已应用：{label}，下一句译文开始生效"
        )

    def _set_language_voice(self, language: str, voice_id: str) -> bool:
        lang = (language or "").strip().lower()
        if lang not in {"zh", "en", "ja", "ko", "ru"}:
            return False
        if not voice_id or voice_id not in self._voice_id_to_label:
            return False
        self._voices_by_language[lang] = voice_id
        self.user_settings["voices_by_language"] = dict(self._voices_by_language)
        try:
            self.user_settings_store.save(self.user_settings)
        except OSError:
            pass
        label = self._voice_id_to_label[voice_id]
        lang_name = LANGUAGE_NAMES.get(lang, lang)
        self._set_preview_button_text(f"已设为{lang_name}输出音色：{label}")
        return True

    def _voice_id_for_language(self, language: str) -> str:
        from pipeline.voices import (
            AUTO_VOICE,
            SAPI_VOICE,
            _SUPERTONIC_DEFAULT_VOICE,
            _SUPERTONIC_PACK_ID,
            default_voice,
            is_voice_pack_installed,
        )

        normalized = (language or "").strip().lower().split("-", 1)[0]
        explicit = self._voices_by_language.get(normalized)
        if explicit and explicit in self._voice_id_to_label and explicit != AUTO_VOICE:
            if explicit.startswith(f"{_SUPERTONIC_PACK_ID}:"):
                if normalized != "zh" and is_voice_pack_installed(_SUPERTONIC_PACK_ID):
                    return explicit
            else:
                return explicit
        selected = self._voice_ids.get("unified")
        if not normalized.startswith(("zh", "en")):
            if selected and selected.startswith(f"{_SUPERTONIC_PACK_ID}:"):
                return selected
            if is_voice_pack_installed(_SUPERTONIC_PACK_ID):
                return _SUPERTONIC_DEFAULT_VOICE
            return SAPI_VOICE
        if selected == AUTO_VOICE or not selected:
            return default_voice(
                "en" if normalized.startswith("en") else "zh",
                MODEL_ROOT / "kokoro-v1_1",
            )
        return selected

    def _get_voice_synthesizer(self) -> Any:
        if self.voice_synthesizer is None:
            from pipeline.voices import LocalVoiceSynthesizer

            volc_tts = None
            if self.user_settings.get("volc_tts_enabled"):
                volc_key = (
                    (os.getenv("VOLC_TTS_API_KEY") or "").strip()
                    or str(self.user_settings.get("volc_api_key") or "").strip()
                    or (os.getenv("VOLC_TRANSLATE_API_KEY") or "").strip()
                )
                if volc_key:
                    from pipeline.volc_tts import (
                        DEFAULT_VOLC_TTS_RESOURCE_ID,
                        DEFAULT_VOLC_TTS_SPEAKER,
                        VolcengineTtsSynthesizer,
                    )

                    resource_id = (
                        str(
                            self.user_settings.get("volc_tts_resource_id") or ""
                        ).strip()
                        or DEFAULT_VOLC_TTS_RESOURCE_ID
                    )
                    speaker = (
                        str(self.user_settings.get("volc_tts_speaker") or "").strip()
                        or DEFAULT_VOLC_TTS_SPEAKER
                    )
                    volc_tts = VolcengineTtsSynthesizer(
                        volc_key,
                        resource_id=resource_id,
                        speaker=speaker,
                    )
            self.voice_synthesizer = LocalVoiceSynthesizer(
                MODEL_ROOT / "kokoro-v1_1",
                volc_tts=volc_tts,
            )
        return self.voice_synthesizer

    def _preview_voice(
        self, voice_id: str | None = None, preview_language: str | None = None
    ) -> None:
        self._stop_voice_preview()
        stop_event = self._preview_stop = threading.Event()
        self._preview_token += 1
        token = self._preview_token
        self._set_preview_button_text("试听中...")
        requested_lang = (preview_language or "").strip().lower().split("-", 1)[0]
        voice_id = voice_id or self._voice_id_for_language(requested_lang or "zh")
        other_lang = LANGUAGES.get(self.other_lang_var.get(), "en")
        my_lang = LANGUAGES.get(self.my_lang_var.get(), "zh")
        preview_samples = {
            "zh": "你好，这是当前音色的中文试听。",
            "en": "Hello, I'll cover the left. Push the point!",
            "ja": "左をカバーするから、ポイントに入って！",
            "ko": "왼쪽을 엄호할 테니까, 거점으로 진입해!",
            "ru": "Я прикрою левый фланг, заходи на точку!",
        }
        if requested_lang in preview_samples:
            preview_lang = requested_lang
        elif voice_id.startswith("supertonic_3_multilang:"):
            if other_lang in {"ja", "ko", "ru", "en"}:
                preview_lang = other_lang
            elif my_lang in {"ja", "ko", "ru", "en"}:
                preview_lang = my_lang
            else:
                preview_lang = "ja"
        else:
            preview_lang = "zh"
        text = preview_samples.get(
            preview_lang,
            "你好，这是当前音色的试听。Hello, this is your voice preview.",
        )
        device_index = self.output_device_map.get(self.output_device_var.get())
        try:
            if self._preview_synth is None:
                from pipeline.voices import LocalVoiceSynthesizer

                self._preview_synth = LocalVoiceSynthesizer(
                    MODEL_ROOT / "kokoro-v1_1"
                )
            thread = threading.Thread(
                target=self._run_voice_preview,
                args=(text, preview_lang, voice_id, device_index, stop_event, token),
                daemon=True,
            )
            self._preview_thread = thread
            thread.start()
        except Exception as exc:
            self._update_voice_selection_ui()
            self.events.put(("tts_error", str(exc)))

    def _set_preview_button_text(self, text: str) -> None:
        if hasattr(self, "voice_library_preview_status"):
            self.voice_library_preview_status.configure(text=text)

    def _run_voice_preview(
        self,
        text: str,
        language: str,
        voice_id: str,
        device_index: int | None,
        stop_event: threading.Event,
        token: int,
    ) -> None:
        output_path = (
            PROJECT_ROOT
            / "temp"
            / "preview"
            / f"preview-{threading.get_ident()}-{time.time_ns()}.wav"
        )
        try:
            from audio.playback import AudioOutputPlayer
            from pipeline.voices import AUTO_VOICE, default_voice

            assert self._preview_synth is not None
            player = AudioOutputPlayer()
            try:
                if voice_id == AUTO_VOICE:
                    other_lang = LANGUAGES.get(self.other_lang_var.get(), "en")
                    my_lang = LANGUAGES.get(self.my_lang_var.get(), "zh")
                    samples = {
                        "zh": "你好，这是中文译文试听。",
                        "en": "Hello, this is the English voice preview.",
                        "ja": "左をカバーするから、ポイントに入って！",
                        "ko": "왼쪽을 엄호할 테니까, 거점으로 진입해!",
                        "ru": "Я прикрою левый фланг, заходи на точку!",
                    }
                    lang_order = [my_lang]
                    if other_lang != my_lang:
                        lang_order.append(other_lang)
                    jobs = tuple(
                        (
                            samples.get(lang, samples["en"]),
                            lang,
                            self._voice_id_for_language(lang),
                        )
                        for lang in lang_order
                    )
                else:
                    jobs = ((text, language, voice_id),)
                for job_text, job_language, job_voice in jobs:
                    if stop_event.is_set():
                        return
                    self._preview_synth.synthesize(
                        job_text,
                        job_language,
                        output_path,
                        voice=job_voice,
                    )
                    if stop_event.is_set():
                        return
                    player.play_wav(
                        output_path,
                        device_index=device_index,
                        stop_event=stop_event,
                    )
            finally:
                player.close()
        except Exception as exc:
            if not stop_event.is_set():
                self.events.put(("tts_error", str(exc)))
        finally:
            try:
                output_path.unlink(missing_ok=True)
            except OSError:
                pass
            self.events.put(("preview_done", token))

    def _stop_voice_preview(self) -> None:
        self._preview_stop.set()

    def _on_tts_toggle(self) -> None:
        if self.opponent_tts_var.get():
            self._tts_enabled.set()
            return
        self._tts_enabled.clear()
        if self.speech_service is not None:
            self.speech_service.clear_pending()

    def _on_self_tts_toggle(self) -> None:
        if self.self_tts_var.get():
            if self.ptt_key_vk is None:
                self.self_tts_var.set(False)
                self._set_status("请先设置说话按键")
                return
            if self.running and self.mic_engine is None:
                self.self_tts_var.set(False)
                self._set_status("请先停止会话，开启我方播报后再开始翻译")
                return
            if self.running:
                if self.virtual_output_map.get(self.virtual_output_var.get()) is None:
                    self.self_tts_var.set(False)
                    self._set_status("请先在设置中选择虚拟麦克风输出设备")
                    return
                self._ptt_mode = True
                self._ptt_key_down = False
                self._ptt_capturing = False
                if self.mic_engine is not None:
                    self.mic_engine.pause()
                self._set_status(self._ptt_ready_text())
                self._set_mic_status(
                    f"麦克风待机：按住 {self.ptt_key_name} 说话",
                    "#86868b",
                )
            self.mic_var.set(True)
            return
        self._stop_self_speech_service()
        self.mic_var.set(False)
        if self.running and self._ptt_mode:
            self._ptt_mode = False
            self._ptt_key_down = False
            self._ptt_capturing = False
            if self.mic_engine is not None:
                self.mic_engine.pause()
        self._set_mic_level(0.0)
        self._set_mic_status("麦克风未开启", "#86868b")

    def _ptt_ready_text(self) -> str:
        if not self.ptt_key_vk:
            return "未设置说话按键"
        return f"就绪 · 按住{self.ptt_key_name}说话"

    def _ptt_hint_text(self) -> str:
        if not self.ptt_key_vk:
            return "未设置说话按键"
        return f"按住 {self.ptt_key_name} 说话并翻译"

    def _refresh_ptt_hint(self) -> None:
        if not self.running and not self._mic_test_running:
            self._set_mic_status(self._ptt_hint_text(), "#86868b")

    def _get_user32(self) -> Any:
        if self._user32 is None:
            import ctypes

            self._user32 = ctypes.windll.user32
        return self._user32

    def _start_ptt_key_capture(self) -> None:
        self._capturing_ptt_key = True
        self._ptt_capture_started = time.monotonic()
        self.ptt_key_var.set("请按下按键…")
        self._set_status("请按下新的说话按键，按 Esc 取消")

    def _clear_ptt_key(self) -> None:
        self._capturing_ptt_key = False
        self.ptt_key_vk = None
        self.ptt_key_name = ""
        self.ptt_key_var.set("未设置")
        if self.self_tts_var.get():
            self.self_tts_var.set(False)
            self._on_self_tts_toggle()
        self.user_settings["ptt_key_vk"] = None
        self.user_settings["ptt_key_name"] = ""
        self._save_user_settings()
        self._refresh_ptt_hint()
        self._set_status("已清除说话按键")

    def _poll_ptt_key_capture(self) -> None:
        if not self._capturing_ptt_key:
            return
        if time.monotonic() - self._ptt_capture_started < 0.12:
            return
        vk = detect_pressed_key(self._get_user32())
        if vk is None:
            return
        if vk == 0x1B:
            self._capturing_ptt_key = False
            self.ptt_key_var.set(self.ptt_key_name or "未设置")
            self._set_status("已取消设置说话按键")
            return
        self.ptt_key_vk = vk
        self.ptt_key_name = key_display_name(vk)
        self._capturing_ptt_key = False
        self.ptt_key_var.set(self.ptt_key_name)
        self._refresh_ptt_hint()
        self.user_settings["ptt_key_vk"] = vk
        self.user_settings["ptt_key_name"] = self.ptt_key_name
        self._save_user_settings()
        self._ptt_key_down = False
        if not self.running:
            self.self_tts_var.set(True)
        if self._ptt_mode:
            self._set_status(self._ptt_ready_text())
        else:
            self._set_status(f"已设置我方说话按键：{self.ptt_key_name}")

    def _set_mic_status(self, text: str, color: str = "#86868b") -> None:
        if not hasattr(self, "mic_test_status_label"):
            return
        cache_key = f"{text}|{color}"
        if self._mic_status_cache == cache_key:
            return
        self._mic_status_cache = cache_key
        self.mic_test_status_label.configure(text=text, fg=color)

    def _draw_mic_level(self) -> None:
        canvas = getattr(self, "mic_level_canvas", None)
        if canvas is None or not canvas.winfo_exists():
            return
        width = max(1, canvas.winfo_width())
        height = max(1, canvas.winfo_height())
        canvas.delete("all")
        ratio = max(0.0, min(1.0, self._mic_level * 7.0))
        if ratio > 0:
            canvas.create_rectangle(
                0,
                0,
                max(2, int(width * ratio)),
                height,
                fill="#34c759",
                outline="",
            )

    def _set_mic_level(self, level: float) -> None:
        self._mic_level = max(0.0, min(1.0, float(level)))
        self._draw_mic_level()

    def _on_mic_source_changed(self) -> None:
        self._remember_device_settings()
        if not hasattr(self, "mic_test_status_label"):
            return
        if self._mic_test_running:
            self._mic_test_stop.set()
        if not self.running:
            self._set_mic_level(0.0)
            selected = self.mic_source_var.get()
            if selected == "不使用麦克风":
                self._set_mic_status("当前选择了“不使用麦克风”", "#b45309")
            else:
                self._set_mic_status("麦克风未测试，可点击“测试麦克风”", "#86868b")

    def _toggle_mic_test(self) -> None:
        if self._mic_test_running:
            self._mic_test_stop.set()
            self.mic_test_button.configure(text="正在停止…")
            return
        if self.running:
            self._set_mic_status("请先停止会话再测试麦克风", "#b45309")
            return
        if self.mic_source_var.get() == "不使用麦克风":
            self._set_mic_status("当前选择了“不使用麦克风”", "#b45309")
            return
        self._mic_test_stop = threading.Event()
        self._mic_test_running = True
        self.mic_test_button.configure(text="停止测试")
        self._set_mic_level(0.0)
        self._set_mic_status("正在测试麦克风，请说话…", "#0071e3")
        device_index = self.mic_map.get(self.mic_source_var.get())
        threading.Thread(
            target=self._run_mic_test,
            args=(device_index, self._mic_test_stop),
            daemon=True,
        ).start()

    def _run_mic_test(
        self, device_index: int | None, stop_event: threading.Event
    ) -> None:
        try:
            import pyaudiowpatch as pyaudio
            from audio.microphone import (
                open_microphone_stream,
                resample_to_mono,
                signal_level,
            )

            audio = pyaudio.PyAudio()
            stream = None
            peak = 0.0
            started = time.monotonic()
            try:
                stream, mic_format = open_microphone_stream(
                    pyaudio, audio, device_index
                )
                while (
                    not stop_event.is_set()
                    and time.monotonic() - started < 5.0
                ):
                    data = stream.read(
                        mic_format.frames_per_buffer,
                        exception_on_overflow=False,
                    )
                    samples = resample_to_mono(
                        data,
                        mic_format.channels,
                        mic_format.sample_rate,
                        16000,
                    )
                    level = signal_level(samples)
                    peak = max(peak, level)
                    self.events.put(("mic_test_level", level))
            finally:
                if stream is not None:
                    stream.stop_stream()
                    stream.close()
                audio.terminate()
            if stop_event.is_set():
                self.events.put(("mic_test_done", ("stopped", "")))
            elif peak >= 0.004:
                self.events.put(("mic_test_done", ("ok", "")))
            else:
                self.events.put(("mic_test_done", ("silent", "")))
        except Exception as exc:
            self.events.put(("mic_test_done", ("error", str(exc))))

    def _on_mic_toggle(self) -> None:
        if not self.mic_var.get():
            if self.self_tts_var.get():
                self.self_tts_var.set(False)
            self._on_self_tts_toggle()
            if self.running and self.mic_engine is not None:
                self.mic_engine.pause()
                self._ptt_mode = False
                self._ptt_key_down = False
                self._ptt_capturing = False
            return
        if (
            self.running
            and self.mic_engine is not None
            and not self._ptt_mode
        ):
            self.mic_engine.resume()

    def _speak_translation(self, text: str, language: str) -> None:
        if not self.opponent_tts_var.get():
            return
        cleaned = (text or "").strip()
        if not cleaned:
            return
        try:
            if self.speech_service is None:
                from pipeline.tts import SpeechService

                self.speech_service = SpeechService(
                    output_device_index=self.output_device_map.get(
                        self.output_device_var.get()
                    ),
                    synthesizer=self._get_voice_synthesizer(),
                    close_synthesizer=False,
                    on_error=lambda message: self.events.put(("tts_error", message)),
                )
            else:
                self.speech_service.set_output_device(
                    self.output_device_map.get(self.output_device_var.get())
                )
            self.speech_service.speak(
                cleaned,
                language or "zh",
                self._voice_id_for_language(language or "zh"),
            )
        except Exception as exc:
            self.events.put(("tts_error", str(exc)))

    def _speak_self_translation(self, text: str, language: str) -> None:
        if not self.self_tts_var.get():
            return
        cleaned = (text or "").strip()
        if not cleaned:
            return
        device_index = self.virtual_output_map.get(self.virtual_output_var.get())
        if device_index is None:
            self.events.put(("tts_error", "未选择虚拟麦克风输出设备"))
            return
        try:
            if self.self_speech_service is None:
                from pipeline.tts import SpeechService

                self.self_speech_service = SpeechService(
                    output_device_index=device_index,
                    synthesizer=self._get_voice_synthesizer(),
                    close_synthesizer=False,
                    on_error=lambda message: self.events.put(("tts_error", message)),
                )
            else:
                self.self_speech_service.set_output_device(device_index)
            self.self_speech_service.speak(
                cleaned,
                language or "en",
                self._voice_id_for_language(language or "en"),
            )
        except Exception as exc:
            self.events.put(("tts_error", str(exc)))

    def _stop_self_speech_service(self) -> None:
        service = self.self_speech_service
        self.self_speech_service = None
        if service is not None:
            try:
                service.close()
            except Exception:
                pass

    def _stop_speech_services(self) -> None:
        opponent_service = self.speech_service
        self.speech_service = None
        self._stop_self_speech_service()
        for service in (opponent_service,):
            if service is None:
                continue
            try:
                service.close()
            except Exception:
                pass
        synthesizer = self.voice_synthesizer
        self.voice_synthesizer = None
        if synthesizer is not None:
            try:
                synthesizer.close()
            except Exception:
                pass

    def start_session(self) -> None:
        if self.running:
            return
        ptt_mode = bool(self.self_tts_var.get())
        if ptt_mode and self.ptt_key_vk is None:
            self.self_tts_var.set(False)
            self._set_status("请先设置说话按键")
            return
        mic_enabled = ptt_mode and self.mic_source_var.get() != "不使用麦克风"
        if not self.opponent_var.get() and not mic_enabled:
            self._set_status("请至少启用一条语音翻译链路")
            return
        if ptt_mode:
            virtual_index = self.virtual_output_map.get(self.virtual_output_var.get())
            if virtual_index is None:
                self._set_status("请先在设置中选择虚拟麦克风输出设备")
                return
            if self.mic_source_var.get() == "不使用麦克风":
                self._set_status("请先在左下角选择我方输入麦克风")
                return
            if self.opponent_tts_var.get():
                opponent_index = self.output_device_map.get(
                    self.output_device_var.get()
                )
                if opponent_index == virtual_index:
                    self._set_status("对方播报与虚拟麦克风不能使用同一输出设备")
                    return
        other = LANGUAGES.get(self.other_lang_var.get(), "en")
        mine = LANGUAGES.get(self.my_lang_var.get(), "zh")
        translator = TRANSLATORS.get(self.translator_var.get(), "argos")
        fallback = bool(self.fallback_var.get())
        if self.source_mode_var.get() == "application":
            label = self.source_var.get()
            if label not in self.source_map or self.source_map[label][0] != APPLICATION_KIND:
                self._set_status("请先选择要采集的软件")
                return
            kind, pid = self.source_map[label]
        else:
            kind, pid = SYSTEM_KIND, None

        self._stop_speech_services()
        if self.opponent_tts_var.get():
            self._tts_enabled.set()
        else:
            self._tts_enabled.clear()
        self._ptt_mode = ptt_mode
        self._ptt_key_down = False
        self._ptt_capturing = False
        self._stop_requested = False
        self._active_history = self.history_store.create_session(
            my_language=mine,
            other_language=other,
        )
        self._set_running_state(True)
        self.paused = False
        self.pause_button.configure(text="暂停收音")
        self._append_system("翻译会话已开始")
        self._set_status("启动中...")
        if ptt_mode:
            self._set_mic_status(
                f"麦克风待机：按住 {self.ptt_key_name} 说话",
                "#86868b",
            )
        else:
            self._set_mic_status("麦克风未开启", "#86868b")
        if self.overlay_var.get():
            self.overlay.show(
                "等待语音...",
                self_text="等待我方语音...",
            )
        self.worker = threading.Thread(
            target=self._run_session,
            args=(kind, pid, other, mine, translator, fallback,
                  mic_enabled,
                  self.mic_map.get(self.mic_source_var.get()),
                  ptt_mode),
            daemon=True,
        )
        self.worker.start()

    def _run_session(
        self,
        kind: str,
        pid: int | None,
        source_language: str,
        target_language: str,
        translator: str,
        fallback: bool,
        mic_enabled: bool,
        mic_index: int | None,
        ptt_mode: bool,
    ) -> None:
        try:
            from pipeline.mt import (
                ensure_argos_packages,
                missing_argos_pairs,
                provider_from_environment,
                warm_argos_translations,
            )
            from pipeline.realtime import RealtimeEngine
            from audio.sources import build_capture_target

            target = build_capture_target(kind, pid, None)
            # 统一用术语库包装翻译器，使离线 Argos 与百度/火山在线翻译均生效
            provider = GlossaryProvider(
                provider_from_environment(translator, MODEL_ROOT / "argos", fallback),
                self.glossary_store,
            )
            if translator == "argos":
                pairs = [(source_language, target_language)]
                if mic_enabled:
                    pairs.append((target_language, source_language))
                if self._stop_requested:
                    return
                missing = missing_argos_pairs(MODEL_ROOT / "argos", tuple(pairs))
                if missing:
                    if self._stop_requested:
                        return
                    label = ", ".join(f"{s}→{t}" for s, t in missing)
                    self.events.put(("status", f"正在下载离线语言包: {label}..."))
                    ensure_argos_packages(MODEL_ROOT / "argos", tuple(pairs))
                if self._stop_requested:
                    return
                self.events.put(("status", "准备离线翻译..."))
                warm_argos_translations(MODEL_ROOT / "argos", tuple(pairs))
                if self._stop_requested:
                    return
            if self._stop_requested:
                return
            self.events.put(("status", "准备识别模型..."))
            model = self._get_or_load_whisper_model()
            if self._stop_requested:
                return
            device_label = getattr(model, "_resolved_device", "CPU")
            self.events.put(
                (
                    "model_device",
                    "GPU CUDA" if device_label == "GPU" else "CPU INT8",
                )
            )
            should_pause = None
            if kind == SYSTEM_KIND:
                should_pause = lambda: (
                    self._tts_enabled.is_set()
                    and self.speech_service is not None
                    and self.speech_service.is_busy
                )
            engine = RealtimeEngine(
                model=model,
                provider=provider,
                source_language=source_language,
                target_language=target_language,
                on_subtitle=lambda event: self.events.put(
                    ("subtitle", ("opponent", event, target_language))
                ),
                on_status=lambda message: self.events.put(("status", message)),
                should_pause=should_pause,
            )
            self.engine = engine
            ready_text = f"监听中 · {device_label}"
            if ptt_mode:
                ready_text = (
                    f"监听中 · {device_label} · 按住{self.ptt_key_name}说话"
                )
            self.events.put(("status", ready_text))
            if mic_enabled:
                # 我方麦克风译文同样经过术语库包装，确保双向战术术语生效
                mic_provider = GlossaryProvider(
                    provider_from_environment(translator, MODEL_ROOT / "argos", fallback),
                    self.glossary_store,
                )
                mic_engine = RealtimeEngine(
                    model=model,
                    provider=mic_provider,
                    source_language=target_language,
                    target_language=source_language,
                    on_subtitle=lambda event: self.events.put(
                        ("subtitle", ("self", event, source_language))
                    ),
                    on_original=lambda text: self.events.put(
                        ("self_original", text)
                    ),
                    on_level=lambda level: self.events.put(
                        ("mic_level", level)
                    ),
                    on_status=lambda message: self.events.put(("status", f"我方: {message}")),
                )
                self.mic_engine = mic_engine
                self.mic_worker = threading.Thread(
                    target=self._run_microphone,
                    args=(mic_engine, mic_index, ptt_mode),
                    daemon=True,
                )
                self.mic_worker.start()
            engine.run_stream(target)
        except Exception as exc:
            self.events.put(("error", str(exc)))
        finally:
            if self.mic_engine is not None:
                self.mic_engine.stop()
            self.events.put(("stopped", None))

    def _run_microphone(
        self, engine: Any, device_index: int | None, start_paused: bool = False
    ) -> None:
        try:
            engine.run_microphone(device_index, start_paused=start_paused)
        except Exception as exc:
            self.events.put(("error", f"麦克风: {exc}"))

    def toggle_pause(self) -> None:
        if not self.running or self.engine is None:
            return
        self.paused = not self.paused
        if self.paused:
            self.engine.pause()
            if self.mic_engine is not None:
                self.mic_engine.pause()
            self._ptt_key_down = False
            self._ptt_capturing = False
            self.pause_button.configure(text="继续收音")
            self._stop_listening_pulse()
            self.dot_label.configure(text="● 已暂停")
            if hasattr(self, "opponent_lane_state"):
                self.opponent_lane_state.configure(text="已暂停", fg="#ffb44a")
            if hasattr(self, "mine_lane_state"):
                self.mine_lane_state.configure(text="已暂停", fg="#ffb44a")
            self._tween(
                "dot_color",
                180,
                lambda value: self.dot_label.configure(
                    fg=_mix_color(ACCENT, "#d97706", value)
                ),
                easing=_ease_out_cubic,
            )
            self._set_status("已暂停收音")
        else:
            self.engine.resume()
            self.pause_button.configure(text="暂停收音")
            self.dot_label.configure(text="● 监听中", fg=ACCENT)
            if hasattr(self, "opponent_lane_state"):
                self.opponent_lane_state.configure(text="正在收音", fg="#69b7ff")
            if hasattr(self, "mine_lane_state"):
                self.mine_lane_state.configure(
                    text=(
                        f"按住 {self.ptt_key_name}"
                        if self._ptt_mode and self.ptt_key_name
                        else "等待语音"
                    ),
                    fg="#c4c7ce",
                )
            self._start_listening_pulse()
            self._set_status("监听中")

    def stop_session(self) -> None:
        self._stop_requested = True
        if self.engine is not None:
            self.engine.stop()
        if self.mic_engine is not None:
            self.mic_engine.stop()
        self._stop_speech_services()
        self._ptt_key_down = False
        self._ptt_capturing = False
        self._ptt_mode = False
        self._set_status("正在停止...")

    def _on_overlay_toggle(self) -> None:
        if self.overlay_var.get():
            if self.running:
                self.overlay.show(
                    "等待语音...",
                    self_text="等待我方语音...",
                )
            else:
                self._show_overlay_preview()
        else:
            self.overlay.hide()

    def _show_overlay_preview(self) -> None:
        self.overlay.show(
            "Hello, this is the other player.\n你好，这是对方的翻译字幕。",
            self_text="你好，这是我方语音。\nHello, this is my translated voice.",
        )

    def _preview_overlay(self) -> None:
        if self.running:
            self.overlay.show(
                "等待语音...",
                self_text="等待我方语音...",
            )
            return
        self.overlay_var.set(True)
        self._show_overlay_preview()

    def _open_overlay_settings(self) -> None:
        self.overlay.open_settings()

    def _open_app_settings(self) -> None:
        menu = getattr(self, "mic_menu", None)
        if menu is not None and menu.winfo_exists():
            self._close_mic_menu(menu)
        window = self.app_settings_window
        window.title(f"{APP_NAME} · 设置")
        self._show_settings_home()
        self._set_settings_nav_active("设置")
        self._cancel_tween("settings_window")
        if window.winfo_exists() and window.state() != "withdrawn":
            try:
                window.attributes("-alpha", 1.0)
            except tk.TclError:
                pass
            window.deiconify()
            window.lift()
            window.focus_force()
            return
        self.root.update_idletasks()
        width, height = 860, 650
        x = max(0, self.root.winfo_x() + (self.root.winfo_width() - width) // 2)
        y = max(0, self.root.winfo_y() + (self.root.winfo_height() - height) // 2)
        window.geometry(f"{width}x{height}+{x}+{y + 14}")
        try:
            window.attributes("-alpha", 0.0)
        except tk.TclError:
            pass
        window.deiconify()
        window.lift()

        def update(value: float) -> None:
            window.geometry(
                f"{width}x{height}+{x}+{round(y + (1 - value) * 14)}"
            )
            window.attributes("-alpha", value)

        self._tween(
            "settings_window",
            240,
            update,
            easing=_ease_out_cubic,
            done=window.focus_force,
        )
        window.after(80, lambda: apply_windows_chrome(window))

    def _open_mic_menu(self) -> None:
        existing = getattr(self, "mic_menu", None)
        if existing is not None and existing.winfo_exists():
            self._close_mic_menu(existing)
            return

        self.root.update_idletasks()
        options = list(self.mic_map.items()) or [("系统默认麦克风", None)]
        rows = min(4, max(1, len(options)))
        target_height = 104 + rows * 27
        panel_width = max(1, self.sidebar_panel.winfo_width())
        menu_width = max(140, min(panel_width - 12, 204))
        menu = self.mic_menu = RoundedPanel(
            self.sidebar_panel,
            background=SURFACE,
            fill="#ffffff",
            outline="#cbd7e8",
            radius=14,
            inset=5,
            fixed_body_height=max(1, target_height - 10),
        )
        menu._target_height = target_height

        frame = tk.Frame(menu.body, bg="#ffffff")
        frame.pack(fill="both", expand=True, padx=4, pady=4)
        header = tk.Frame(frame, bg="#ffffff")
        header.pack(fill="x")
        header_title = tk.Label(
            header,
            text="输入设备",
            bg="#ffffff",
            fg="#6e6e73",
            anchor="w",
            padx=6,
            pady=6,
            font=("Microsoft YaHei UI", 8, "bold"),
        )
        header_title.pack(side="left")

        fixed = tk.Frame(frame, bg="#f2f7fe")
        fixed.pack(side="bottom", fill="x", pady=(4, 0))

        def select_no_mic() -> None:
            self.mic_var.set(False)
            self._on_mic_toggle()
            self._close_mic_menu(menu)

        fixed_option = tk.Radiobutton(
            fixed,
            text="不使用麦克风\n只听对方，不上传我的声音",
            value="不使用麦克风",
            variable=self.mic_source_var,
            indicatoron=True,
            anchor="w",
            bg="#f2f7fe",
            activebackground="#e8f2fd",
            selectcolor="#e8f2fd",
            relief="flat",
            padx=5,
            pady=4,
            font=("Microsoft YaHei UI", 8),
            wraplength=max(112, menu_width - 46),
            justify="left",
            command=select_no_mic,
        )
        fixed_option.pack(fill="x")

        list_area = tk.Frame(frame, bg="#ffffff")
        list_area.pack(fill="both", expand=True, padx=4)
        canvas = tk.Canvas(
            list_area,
            bg="#ffffff",
            highlightthickness=0,
            bd=0,
            width=120,
            yscrollincrement=27,
        )
        scroll_content = tk.Frame(canvas, bg="#ffffff")
        scroll_content.bind("<Configure>", lambda _: canvas.configure(scrollregion=canvas.bbox("all")))
        content_window = canvas.create_window((0, 0), window=scroll_content, anchor="nw")
        canvas.bind("<Configure>", lambda event: canvas.itemconfigure(content_window, width=event.width))
        canvas.pack(fill="both", expand=True)

        menu._device_canvas = canvas
        menu._scroll_content = scroll_content
        menu._fixed_option = fixed_option

        option_font = tkfont.Font(family="Microsoft YaHei UI", size=8)
        max_text_width = max(86, menu_width - 56)
        tip_label = tk.Label(
            menu.body,
            text="",
            bg="#f2f7fe",
            fg="#1e3a8a",
            anchor="w",
            justify="left",
            padx=8,
            pady=5,
            highlightthickness=1,
            highlightbackground="#c7d8f8",
            wraplength=max(104, menu_width - 52),
            font=("Microsoft YaHei UI", 8),
        )
        menu._tip_label = tip_label

        def fit_device_name(label: str) -> str:
            if option_font.measure(label) <= max_text_width:
                return label
            clipped = label
            while len(clipped) > 1 and option_font.measure(clipped + "…") > max_text_width:
                clipped = clipped[:-1]
            return clipped.rstrip() + "…"

        def scroll_devices(event: tk.Event) -> str:
            tip_label.place_forget()
            if getattr(event, "num", None) == 4:
                steps = -1
            elif getattr(event, "num", None) == 5:
                steps = 1
            else:
                delta = getattr(event, "delta", 0)
                steps = -1 if delta > 0 else 1 if delta < 0 else 0
            if steps:
                canvas.yview_scroll(steps, "units")
            return "break"

        def show_tip(_event: tk.Event, full_name: str) -> None:
            tip_label.configure(text=full_name)
            tip_label.place(
                relx=0.5,
                rely=1.0,
                y=-57,
                anchor="s",
                relwidth=1.0,
                width=-22,
            )
            tip_label.lift()

        def hide_tip(_event: tk.Event) -> None:
            tip_label.place_forget()

        wheel_widgets: list[tk.Widget] = [
            menu,
            frame,
            header,
            header_title,
            fixed,
            fixed_option,
            list_area,
            canvas,
            scroll_content,
            tip_label,
        ]
        for label, _index in options:
            display = fit_device_name(label)
            option = tk.Radiobutton(
                scroll_content,
                text=display,
                value=label,
                variable=self.mic_source_var,
                indicatoron=True,
                anchor="w",
                bg="#ffffff",
                activebackground="#f2f7fe",
                selectcolor="#ffffff",
                relief="flat",
                padx=4,
                pady=2,
                font=("Microsoft YaHei UI", 8),
                command=lambda: self._close_mic_menu(menu),
            )
            option.pack(fill="x")
            wheel_widgets.append(option)
            if display != label:
                option.bind("<Enter>", lambda event, full=label: show_tip(event, full), add="+")
                option.bind("<Leave>", hide_tip, add="+")
                self._bind_button_hover(option, "#f2f7fe", base_color="#ffffff")

        for widget in wheel_widgets:
            widget.bind("<MouseWheel>", scroll_devices, add="+")
            widget.bind("<Button-4>", scroll_devices, add="+")
            widget.bind("<Button-5>", scroll_devices, add="+")

        self._layout_mic_menu(menu, float(target_height))
        tk.Misc.tkraise(menu)
        self._animate_widget_color(self.mic_button, "#e8f2fd", 140)

    def _close_app_settings(self) -> None:
        if self._capturing_ptt_key:
            self._capturing_ptt_key = False
            self.ptt_key_var.set(self.ptt_key_name or "未设置")
        window = self.app_settings_window
        if not window.winfo_exists() or window.state() == "withdrawn":
            return
        try:
            start_alpha = float(window.attributes("-alpha"))
        except (tk.TclError, ValueError):
            start_alpha = 1.0
        x = window.winfo_x()
        y = window.winfo_y()
        width = max(1, window.winfo_width())
        height = max(1, window.winfo_height())

        def update(value: float) -> None:
            window.attributes("-alpha", start_alpha * (1 - value))
            window.geometry(
                f"{width}x{height}+{x}+{round(y + value * 10)}"
            )

        def finish_close() -> None:
            window.withdraw()
            window.attributes("-alpha", 1.0)
            if hasattr(self, "settings_button") and self.settings_button.winfo_exists():
                self.settings_button.focus_set()

        self._tween(
            "settings_window",
            140,
            update,
            easing=_ease_in_cubic,
            done=finish_close,
        )

    def _handle_escape(self, _event: tk.Event | None = None) -> str | None:
        window = getattr(self, "app_settings_window", None)
        if (
            window is not None
            and window.winfo_exists()
            and window.state() != "withdrawn"
        ):
            self._close_app_settings()
            return "break"
        menu = getattr(self, "mic_menu", None)
        if menu is not None and menu.winfo_exists():
            self._close_mic_menu(menu)
            return "break"
        picker = getattr(self, "app_picker_shell", None)
        if picker is not None and picker.winfo_manager():
            self._show_realtime_page()
            return "break"
        return None

    def _append_system(self, text: str) -> None:
        self._ui_message_serial += 1
        self.ui_messages.append(
            {
                "id": self._ui_message_serial,
                "kind": "system",
                "text": str(text),
            }
        )
        self.chat.configure(state="normal")
        self.chat.insert("end", f"\n{text}\n", "system")
        self.chat.configure(state="disabled")
        self.chat.see("end")

    def _append_subtitle(
        self, speaker: str, event: Any, tts_language: str | None = None
    ) -> None:
        if speaker == "opponent" and not self.opponent_var.get():
            return
        if (
            speaker == "self"
            and not self.self_overlay_var.get()
            and not self.self_tts_var.get()
        ):
            return
        if self._active_history is not None:
            if speaker == "opponent":
                source_language = str(
                    self._active_history.get("other_language", "en")
                )
                target_language = str(
                    self._active_history.get("my_language", "zh")
                )
            else:
                source_language = str(
                    self._active_history.get("my_language", "zh")
                )
                target_language = str(
                    self._active_history.get("other_language", "en")
                )
            self.history_store.add_entry(
                self._active_history,
                speaker=speaker,
                session_time=event.session_time,
                original=event.original,
                translated=event.translated,
                source_language=source_language,
                target_language=target_language,
            )
        self._ui_message_serial += 1
        self.ui_messages.append(
            {
                "id": self._ui_message_serial,
                "kind": "subtitle",
                "speaker": "self" if speaker == "self" else "opponent",
                "time": round(float(event.session_time), 1),
                "original": str(event.original),
                "translated": str(event.translated),
                "ttsLanguage": str(tts_language or ""),
            }
        )
        self.chat.configure(state="normal")
        label = "我方" if speaker == "self" else "对方"
        speaker_tag = "speaker_self" if speaker == "self" else "speaker_opponent"
        self.chat.insert(
            "end",
            f"\n{label} · {event.session_time:4.1f}s\n",
            speaker_tag,
        )
        self.chat.insert("end", f"原文  {event.original}\n", "original")
        highlight_start = self.chat.index("end-1c")
        self.chat.insert("end", f"译文  {event.translated}\n", "translated")
        highlight_end = self.chat.index("end-1c")
        self.chat.configure(state="disabled")
        self.chat.see("end")
        tag = f"fresh_{self._subtitle_flash_index}"
        self._subtitle_flash_index += 1
        self.chat.tag_configure(tag, background="#edf5ff")
        self.chat.tag_add(tag, highlight_start, highlight_end)
        self._tween(
            ("subtitle_flash", tag),
            420,
            lambda value: self.chat.tag_configure(
                tag, background=_mix_color("#edf5ff", SURFACE, value)
            ),
            easing=_ease_out_cubic,
            done=lambda: self.chat.tag_delete(tag),
        )
        if self.overlay_var.get():
            if speaker == "self":
                if self.self_overlay_var.get():
                    self.overlay.update_self(event.original, event.translated)
            else:
                self.overlay.update_opponent(event.original, event.translated)
        if speaker == "opponent":
            language = tts_language or LANGUAGES.get(self.my_lang_var.get(), "zh")
            self._speak_translation(event.translated, language)
        else:
            language = tts_language or LANGUAGES.get(self.other_lang_var.get(), "en")
            self._speak_self_translation(event.translated, language)
            if self._ptt_mode:
                self._set_status(self._ptt_ready_text())
                self._set_mic_level(0.0)
                self._set_mic_status(
                    f"麦克风待机：按住 {self.ptt_key_name} 说话",
                    "#86868b",
                )

    def _ptt_key_is_down(self) -> bool:
        if sys.platform != "win32":
            return False
        return is_key_down(self._get_user32(), self.ptt_key_vk)

    def _poll_push_to_talk(self) -> None:
        if (
            not self.running
            or not self._ptt_mode
            or self.paused
            or self._capturing_ptt_key
            or self.ptt_key_vk is None
        ):
            return
        engine = self.mic_engine
        if engine is None:
            return
        down = self._ptt_key_is_down()
        if down == self._ptt_key_down:
            return
        if down:
            if self.self_speech_service is not None and self.self_speech_service.is_busy:
                self._ptt_key_down = True
                self._ptt_capturing = False
                self._set_status("我方播报中，请松开后稍候再按")
                return
            self._ptt_key_down = True
            self._ptt_capturing = True
            engine.resume()
            self._set_status(
                f"我方收音中（松开{self.ptt_key_name}结束）"
            )
            if hasattr(self, "mine_lane_state"):
                self.mine_lane_state.configure(text="正在收音", fg="#69b7ff")
            self._set_mic_level(0.0)
            self._set_mic_status("麦克风已开启：正在收音…", "#0071e3")
        else:
            self._ptt_key_down = False
            if self._ptt_capturing:
                self._ptt_capturing = False
                engine.flush_and_pause()
                self._set_status("我方翻译中...")
                if hasattr(self, "mine_lane_state"):
                    self.mine_lane_state.configure(text="翻译并播报中", fg="#61d792")
                self._set_mic_level(0.0)
                self._set_mic_status("麦克风已暂停：正在翻译…", "#6e6e73")
                self.root.after(1500, self._restore_ptt_ready)

    def _restore_ptt_ready(self) -> None:
        if not self.running or not self._ptt_mode or self._ptt_key_down:
            return
        if self.status_label.cget("text") == "我方翻译中...":
            self._set_status(self._ptt_ready_text())
        self._set_mic_level(0.0)
        self._set_mic_status(
            f"麦克风待机：按住 {self.ptt_key_name} 说话",
            "#86868b",
        )
        if hasattr(self, "mine_lane_state"):
            self.mine_lane_state.configure(
                text=f"按住 {self.ptt_key_name}",
                fg="#c4c7ce",
            )

    def _poll_events(self) -> None:
        self._poll_ptt_key_capture()
        self._poll_push_to_talk()
        try:
            while True:
                kind, payload = self.events.get_nowait()
                if kind == "self_original":
                    if (
                        not self._stop_requested
                        and self.overlay_var.get()
                        and self.self_overlay_var.get()
                    ):
                        self.overlay.update_self_original(payload)
                    self._set_status("我方识别完成，正在翻译…")
                elif kind == "mic_level":
                    if (
                        not self._mic_test_running
                        and self._ptt_capturing
                        and self.running
                    ):
                        self._set_mic_level(payload)
                        if payload >= 0.004:
                            self._set_mic_status(
                                "麦克风已开启：检测到声音",
                                "#15803d",
                            )
                        else:
                            self._set_mic_status(
                                "麦克风已开启：未检测到声音",
                                "#0071e3",
                            )
                elif kind == "mic_test_level":
                    if self._mic_test_running:
                        self._set_mic_level(payload)
                        if payload >= 0.004:
                            self._set_mic_status(
                                "正在测试：检测到声音",
                                "#15803d",
                            )
                elif kind == "mic_test_done":
                    status, detail = payload
                    self._mic_test_running = False
                    if hasattr(self, "mic_test_button"):
                        self.mic_test_button.configure(text="测试麦克风")
                    self._set_mic_level(0.0)
                    if status == "ok":
                        self._set_mic_status(
                            "测试通过：检测到麦克风声音",
                            "#15803d",
                        )
                    elif status == "silent":
                        self._set_mic_status(
                            "未检测到明显声音，请检查麦克风是否静音或选错设备",
                            "#b45309",
                        )
                    elif status == "stopped":
                        self._set_mic_status("麦克风测试已停止", "#86868b")
                    else:
                        self._set_mic_status(
                            f"麦克风测试失败: {detail}",
                            "#dc2626",
                        )
                elif kind == "subtitle":
                    if not self._stop_requested:
                        self._append_subtitle(*payload)
                elif kind == "status":
                    self._set_status(payload)
                elif kind == "error":
                    self._set_status(f"错误: {payload}")
                    self._append_system(f"错误: {payload}")
                elif kind == "tts_error":
                    self._append_system(f"语音播报失败: {payload}")
                elif kind == "virtual_test_done":
                    ok, detail = payload
                    if hasattr(self, "virtual_test_button"):
                        self.virtual_test_button.configure(
                            state="normal", text="测试我方播报"
                        )
                    if hasattr(self, "virtual_test_status_label"):
                        if ok:
                            self.virtual_test_status_label.configure(
                                text="测试语音已播放，请确认对方是否听到。"
                            )
                        else:
                            self.virtual_test_status_label.configure(
                                text=f"测试播报失败：{detail}"
                            )
                elif kind == "preview_done":
                    if payload == self._preview_token:
                        self._update_voice_selection_ui()
                elif kind == "voice_pack_progress":
                    pack_id, message = payload
                    label = self._voice_pack_status_labels.get(pack_id)
                    if label is not None and label.winfo_exists():
                        label.configure(text=message)
                elif kind == "voice_pack_done":
                    self._voice_pack_downloading = None
                    self._refresh_voice_options()
                    self._refresh_voice_library_ui()
                    self._append_system(f"音色包已安装: {payload}")
                elif kind == "voice_pack_error":
                    pack_id, message = payload
                    self._voice_pack_downloading = None
                    self._refresh_voice_library_ui()
                    label = self._voice_pack_status_labels.get(pack_id)
                    if label is not None and label.winfo_exists():
                        label.configure(text=f"下载失败: {message}")
                    self._append_system(f"音色包下载失败: {message}")
                elif kind == "voice_import_progress":
                    if self.voice_import_status.winfo_exists():
                        self.voice_import_status.configure(text=payload)
                elif kind == "voice_import_done":
                    self._voice_importing = False
                    self._refresh_voice_options()
                    self._refresh_voice_library_ui()
                    if self.voice_import_status.winfo_exists():
                        self.voice_import_status.configure(
                            text="导入成功：返回实时翻译即可选择新增音色"
                        )
                    self._append_system(f"本地音色包已导入: {payload}")
                elif kind == "voice_import_error":
                    self._voice_importing = False
                    self._refresh_voice_library_ui()
                    if self.voice_import_status.winfo_exists():
                        self.voice_import_status.configure(
                            text=f"导入失败: {payload}"
                        )
                    self._append_system(f"音色包导入失败: {payload}")
                elif kind == "model_device":
                    self.model_device_label.configure(text=f"本地推理 · {payload}")
                elif kind == "stopped":
                    self._finalize_active_history()
                    self.engine = None
                    self.mic_engine = None
                    self._ptt_mode = False
                    self._ptt_key_down = False
                    self._ptt_capturing = False
                    self._stop_requested = False
                    self._stop_speech_services()
                    self._set_running_state(False)
                    self._set_status("已停止")
                    self._set_mic_level(0.0)
                    self._set_mic_status("麦克风未开启", "#86868b")
                    self._append_system("翻译会话已停止")
                    self.overlay.hide()
        except queue.Empty:
            pass
        self._poll_job = self.root.after(25, self._poll_events)

    def _finalize_active_history(self, *, refresh: bool = True) -> None:
        session = self._active_history
        self._active_history = None
        if session is None:
            return
        try:
            self.history_store.finish_session(session)
        except Exception as exc:
            if refresh:
                self._append_system(f"历史记录保存失败: {exc}")
            return
        if refresh:
            self._refresh_history_ui()

    def on_close(self) -> None:
        self._mic_test_stop.set()
        self._finalize_active_history(refresh=False)
        self._stop_voice_preview()
        if self._preview_thread is not None:
            self._preview_thread.join(timeout=0.2)
        if self._preview_synth is not None and (
            self._preview_thread is None or not self._preview_thread.is_alive()
        ):
            try:
                self._preview_synth.close()
            except Exception:
                pass
        if self.engine is not None:
            self.engine.stop()
        if self.mic_engine is not None:
            self.mic_engine.stop()
        self._stop_speech_services()
        self.overlay.close()
        self._stop_listening_pulse()
        for job in list(self._tween_jobs.values()):
            try:
                self.root.after_cancel(job)
            except tk.TclError:
                pass
        self._tween_jobs.clear()
        if self._poll_job is not None:
            self.root.after_cancel(self._poll_job)
            self._poll_job = None
        self.root.destroy()


def run_gui(auto_close_seconds: float = 0.0) -> int:
    root = tk.Tk()
    app = TranslatorApp(root)
    if auto_close_seconds > 0:
        root.after(int(auto_close_seconds * 1000), app.on_close)
    root.mainloop()
    return 0

