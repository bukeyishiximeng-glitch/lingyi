"""Floating dual-column subtitle bar and its local display settings."""

from __future__ import annotations

import json
import math
import sys
import time
import tkinter as tk
from dataclasses import asdict, dataclass
from pathlib import Path
from tkinter import colorchooser, ttk
from tkinter import font as tkfont


DEFAULT_SETTINGS = {
    "background": "#1c1c1e",
    "opacity": 0.86,
    "font_color": "#ffffff",
    "font_opacity": 1.0,
    "font_family": "Microsoft YaHei UI",
    "font_size": 15,
    "font_weight": "normal",
    "position": "bottom-center",
    "width": 960,
    "height": 108,
    "bottom_margin": 80,
    "custom_x": -1,
    "custom_y": -1,
    "opponent_translation_only": False,
    "display_mode": "both",
    "live_output": False,
}


@dataclass
class OverlaySettings:
    background: str = DEFAULT_SETTINGS["background"]
    opacity: float = DEFAULT_SETTINGS["opacity"]
    font_color: str = DEFAULT_SETTINGS["font_color"]
    font_opacity: float = DEFAULT_SETTINGS["font_opacity"]
    font_family: str = DEFAULT_SETTINGS["font_family"]
    font_size: int = DEFAULT_SETTINGS["font_size"]
    font_weight: str = DEFAULT_SETTINGS["font_weight"]
    position: str = DEFAULT_SETTINGS["position"]
    width: int = DEFAULT_SETTINGS["width"]
    height: int = DEFAULT_SETTINGS["height"]
    bottom_margin: int = DEFAULT_SETTINGS["bottom_margin"]
    custom_x: int = DEFAULT_SETTINGS["custom_x"]
    custom_y: int = DEFAULT_SETTINGS["custom_y"]
    opponent_translation_only: bool = DEFAULT_SETTINGS[
        "opponent_translation_only"
    ]
    display_mode: str = DEFAULT_SETTINGS["display_mode"]
    live_output: bool = DEFAULT_SETTINGS["live_output"]


def load_settings(path: Path) -> OverlaySettings:
    try:
        values = json.loads(path.read_text(encoding="utf-8"))
        merged = {**DEFAULT_SETTINGS, **values}
        return OverlaySettings(**merged)
    except (OSError, ValueError, TypeError):
        return OverlaySettings()


def save_settings(path: Path, settings: OverlaySettings) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(asdict(settings), ensure_ascii=False, indent=2), encoding="utf-8")


def _blend_hex(start: str, end: str, amount: float) -> str:
    amount = max(0.0, min(1.0, amount))
    try:
        start_rgb = tuple(int(start[i : i + 2], 16) for i in (1, 3, 5))
        end_rgb = tuple(int(end[i : i + 2], 16) for i in (1, 3, 5))
    except (ValueError, TypeError):
        return end
    return "#" + "".join(
        f"{round(a + (b - a) * amount):02x}"
        for a, b in zip(start_rgb, end_rgb)
    )


def _is_valid_hex_color(value: str) -> bool:
    if len(value) != 7 or not value.startswith("#"):
        return False
    try:
        int(value[1:], 16)
        return True
    except ValueError:
        return False


POSITION_LABELS = {
    "bottom-center": "底部居中",
    "top-center": "顶部居中",
    "center": "屏幕居中",
    "custom": "自由拖动",
}
POSITION_CODES = {label: code for code, label in POSITION_LABELS.items()}


class SubtitleOverlay:
    def __init__(self, master: tk.Misc, settings_path: Path | None = None):
        self.master = master
        self.settings_path = settings_path or Path(__file__).resolve().parents[1] / "config" / "overlay.json"
        self.settings = load_settings(self.settings_path)
        self.opponent_text = "等待对方语音..."
        self.opponent_original = "等待对方语音..."
        self.opponent_translated = ""
        self.self_text = "等待我方语音..."
        self.window: tk.Toplevel | None = None
        self.gear_window: tk.Toplevel | None = None
        self.resize_windows: dict[str, tk.Toplevel] = {}
        self.resize_canvases: dict[str, tk.Canvas] = {}
        self.move_window: tk.Toplevel | None = None
        self.settings_window: tk.Toplevel | None = None
        self.visible = False
        self._alpha_job: str | None = None
        self._settings_save_job: str | None = None
        self._resize_drag: tuple[int, int, int, int, int, int, str] | None = None
        self._move_drag: tuple[int, int, int, int] | None = None
        self._resize_hovered: set[str] = set()
        self._move_hovered = False
        self._settings_vars: dict[str, tk.Variable] = {}

    def show(
        self,
        text: str = "等待语音...",
        *,
        self_text: str | None = None,
    ) -> None:
        self._set_opponent_text(text)
        if self_text is not None:
            self.self_text = self_text
        if self.window is None or not self.window.winfo_exists():
            self.window = tk.Toplevel(self.master)
            self.window.overrideredirect(True)
            self.window.attributes("-topmost", True)
            self.window.protocol("WM_DELETE_WINDOW", self.hide)
            self._build_window()
        self.window.deiconify()
        self.window.attributes("-topmost", True)
        self.visible = True
        self._show_gear()
        self._show_resize_handles()
        self._show_move_handle()
        self._place_window()
        self._render(update_alpha=False)
        self._set_click_through()
        self._lift_controls()
        self._fade_alpha(self.settings.opacity, 170)

    def hide(self) -> None:
        was_visible = self.visible
        self.visible = False
        self.close_settings()
        if not was_visible or self.window is None or not self.window.winfo_exists():
            self._finish_hide()
            return
        self._fade_alpha(0.0, 120, self._finish_hide)

    def update_opponent(self, original: str, translated: str) -> None:
        self.opponent_text = f"{original}\n{translated}"
        self.opponent_original = original
        self.opponent_translated = translated
        self._render()

    def update_self(self, original: str, translated: str) -> None:
        self.self_text = f"{original}\n{translated}"
        self._render()

    def update_self_original(self, original: str) -> None:
        """Show recognized self speech immediately while translation is pending."""

        self.self_text = original
        self._render()

    def update_text(self, original: str, translated: str) -> None:
        self.update_opponent(original, translated)

    def _set_opponent_text(self, text: str) -> None:
        self.opponent_text = text
        parts = text.split("\n", 1)
        self.opponent_original = parts[0]
        self.opponent_translated = parts[1] if len(parts) > 1 else ""

    def close(self) -> None:
        for job in (self._alpha_job, self._settings_save_job):
            if job is not None:
                try:
                    self.master.after_cancel(job)
                except tk.TclError:
                    pass
        self._alpha_job = self._settings_save_job = None
        self._save()
        for window in (
            self.settings_window,
            self.move_window,
            *self.resize_windows.values(),
            self.gear_window,
            self.window,
        ):
            if window is not None and window.winfo_exists():
                window.destroy()
        self.settings_window = None
        self.move_window = None
        self.resize_windows.clear()
        self.resize_canvases.clear()
        self.gear_window = None
        self.window = None

    def open_settings(self) -> None:
        if self.settings_window is not None and self.settings_window.winfo_exists():
            self._place_settings_window()
            self.settings_window.deiconify()
            self.settings_window.lift()
            return
        win = self.settings_window = tk.Toplevel(self.master)
        win.overrideredirect(True)
        win.attributes("-topmost", True)
        win.configure(bg="#d2d2d7")
        frame = ttk.Frame(win, padding=(16, 12))
        frame.pack(fill="both", expand=True, padx=1, pady=1)
        header = ttk.Frame(frame)
        header.grid(row=0, column=0, columnspan=3, sticky="ew", pady=(0, 14))
        header.columnconfigure(0, weight=1)
        ttk.Label(header, text="悬浮字幕设置", style="Title.TLabel").grid(row=0, column=0, sticky="w")
        ttk.Button(
            header,
            text="关闭",
            style="Modern.TButton",
            command=self.close_settings,
        ).grid(row=0, column=1, sticky="e")

        background_var = tk.StringVar(value=self.settings.background)
        opacity_var = tk.DoubleVar(value=round(self.settings.opacity * 100))
        font_color_var = tk.StringVar(value=self.settings.font_color)
        font_opacity_var = tk.DoubleVar(
            value=round(self.settings.font_opacity * 100)
        )
        size_var = tk.IntVar(value=self.settings.font_size)
        family_var = tk.StringVar(value=self.settings.font_family)
        weight_var = tk.DoubleVar(
            value=100 if self.settings.font_weight == "bold" else 0
        )
        weight_label_var = tk.StringVar(
            value="加粗" if self.settings.font_weight == "bold" else "正常"
        )
        position_var = tk.StringVar(
            value=POSITION_LABELS.get(
                self.settings.position, POSITION_LABELS["bottom-center"]
            )
        )
        width_var = tk.IntVar(value=self.settings.width)
        height_var = tk.IntVar(value=self.settings.height)
        mode_var = tk.StringVar(value=self.settings.display_mode)
        opponent_only_var = tk.BooleanVar(
            value=self.settings.opponent_translation_only
        )
        live_var = tk.BooleanVar(value=self.settings.live_output)
        self._settings_vars = {
            "width": width_var,
            "height": height_var,
            "position": position_var,
        }

        def apply_live(*_args: object) -> None:
            try:
                background = (
                    background_var.get().strip()
                    or DEFAULT_SETTINGS["background"]
                )
                font_color = (
                    font_color_var.get().strip()
                    or DEFAULT_SETTINGS["font_color"]
                )
                if not _is_valid_hex_color(background) or not _is_valid_hex_color(
                    font_color
                ):
                    return
                weight = "bold" if float(weight_var.get()) >= 50 else "normal"
                weight_label_var.set("加粗" if weight == "bold" else "正常")
                position = POSITION_CODES.get(
                    position_var.get(), "bottom-center"
                )
                new_settings = OverlaySettings(
                    background=background,
                    opacity=max(
                        0.2, min(1.0, float(opacity_var.get()) / 100)
                    ),
                    font_color=font_color,
                    font_opacity=max(
                        0.2, min(1.0, float(font_opacity_var.get()) / 100)
                    ),
                    font_family=(
                        family_var.get().strip()
                        or DEFAULT_SETTINGS["font_family"]
                    ),
                    font_size=max(
                        10, min(32, int(float(size_var.get())))
                    ),
                    font_weight=weight,
                    position=position,
                    width=max(
                        480, min(2400, int(float(width_var.get())))
                    ),
                    height=max(
                        90, min(400, int(float(height_var.get())))
                    ),
                    bottom_margin=max(
                        0, min(500, self.settings.bottom_margin)
                    ),
                    custom_x=self.settings.custom_x,
                    custom_y=self.settings.custom_y,
                    opponent_translation_only=bool(
                        opponent_only_var.get()
                    ),
                    display_mode=mode_var.get(),
                    live_output=bool(live_var.get()),
                )
            except (tk.TclError, ValueError):
                return
            geometry_changed = (
                new_settings.width,
                new_settings.height,
                new_settings.position,
            ) != (
                self.settings.width,
                self.settings.height,
                self.settings.position,
            )
            self.settings = new_settings
            self._place_window()
            self._render()
            if geometry_changed:
                self._place_settings_window()
            if self._settings_save_job is not None:
                try:
                    self.master.after_cancel(self._settings_save_job)
                except tk.TclError:
                    pass
            self._settings_save_job = self.master.after(
                160, self._save_settings_later
            )

        def make_scale(
            variable: tk.Variable,
            start: float,
            end: float,
        ) -> tk.Scale:
            return tk.Scale(
                frame,
                from_=start,
                to=end,
                orient="horizontal",
                showvalue=False,
                variable=variable,
                resolution=1,
                length=160,
                bg="#ffffff",
                troughcolor="#d2d2d7",
                activebackground="#0071e3",
                highlightthickness=1,
                highlightbackground="#e5e5ea",
                highlightcolor="#0071e3",
                bd=0,
                sliderrelief="flat",
                sliderlength=18,
                width=10,
                command=apply_live,
            )

        ttk.Label(frame, text="背景颜色").grid(row=1, column=0, sticky="w", pady=4)
        ttk.Entry(frame, textvariable=background_var, width=12).grid(row=1, column=1, sticky="w", pady=4)
        ttk.Button(frame, text="选择", style="Modern.TButton", command=lambda: self._choose_color(background_var)).grid(row=1, column=2, padx=6)
        ttk.Label(frame, text="背景不透明度").grid(row=2, column=0, sticky="w", pady=4)
        make_scale(opacity_var, 20, 100).grid(row=2, column=1, columnspan=2, sticky="w")
        ttk.Label(frame, text="字体颜色").grid(row=3, column=0, sticky="w", pady=4)
        ttk.Entry(frame, textvariable=font_color_var, width=12).grid(row=3, column=1, sticky="w", pady=4)
        ttk.Button(frame, text="选择", style="Modern.TButton", command=lambda: self._choose_color(font_color_var)).grid(row=3, column=2, padx=6)
        ttk.Label(frame, text="字体不透明度").grid(row=4, column=0, sticky="w", pady=4)
        make_scale(font_opacity_var, 20, 100).grid(row=4, column=1, columnspan=2, sticky="w")
        ttk.Label(frame, text="字体大小").grid(row=5, column=0, sticky="w", pady=4)
        size_box = tk.Spinbox(
            frame,
            from_=10,
            to=32,
            textvariable=size_var,
            width=8,
            command=apply_live,
        )
        size_box.grid(row=5, column=1, sticky="w")
        size_box.bind("<FocusOut>", apply_live)
        size_box.bind("<Return>", apply_live)
        ttk.Label(frame, text="字体").grid(row=6, column=0, sticky="w", pady=4)
        family_entry = ttk.Entry(frame, textvariable=family_var, width=16)
        family_entry.grid(row=6, column=1, columnspan=2, sticky="w")
        family_entry.bind("<FocusOut>", apply_live)
        family_entry.bind("<Return>", apply_live)
        ttk.Label(frame, text="字体粗细").grid(row=7, column=0, sticky="w", pady=4)
        make_scale(weight_var, 0, 100).grid(row=7, column=1, sticky="w")
        ttk.Label(
            frame,
            textvariable=weight_label_var,
            style="Muted.TLabel",
            width=5,
        ).grid(row=7, column=2, sticky="w", padx=(4, 0))
        ttk.Label(frame, text="位置").grid(row=8, column=0, sticky="w", pady=4)
        position_combo = ttk.Combobox(
            frame,
            textvariable=position_var,
            values=tuple(POSITION_LABELS.values()),
            state="readonly",
            width=14,
        )
        position_combo.grid(row=8, column=1, sticky="w")
        position_combo.bind("<<ComboboxSelected>>", apply_live)
        ttk.Label(frame, text="尺寸（宽×高）").grid(row=9, column=0, sticky="w", pady=4)
        width_entry = ttk.Entry(frame, textvariable=width_var, width=8)
        width_entry.grid(row=9, column=1, sticky="w")
        width_entry.bind("<FocusOut>", apply_live)
        width_entry.bind("<Return>", apply_live)
        height_entry = ttk.Entry(frame, textvariable=height_var, width=8)
        height_entry.grid(row=9, column=2, sticky="w")
        height_entry.bind("<FocusOut>", apply_live)
        height_entry.bind("<Return>", apply_live)
        ttk.Label(
            frame,
            text="顶部中间圆点可移动，四个角可拖动缩放",
            style="Muted.TLabel",
        ).grid(row=10, column=0, columnspan=3, sticky="w", pady=(0, 4))
        ttk.Label(frame, text="显示内容").grid(row=11, column=0, sticky="w", pady=4)
        modes = (("both", "对方 + 我方"), ("opponent", "仅对方"), ("self", "仅我方"))
        mode_frame = ttk.Frame(frame)
        mode_frame.grid(row=11, column=1, columnspan=2, sticky="w")
        for value, label in modes:
            ttk.Radiobutton(
                mode_frame,
                text=label,
                value=value,
                variable=mode_var,
                command=apply_live,
            ).pack(anchor="w")
        ttk.Checkbutton(
            mode_frame,
            text="对方只显示译文（隐藏原文）",
            variable=opponent_only_var,
            command=apply_live,
        ).pack(anchor="w", pady=(4, 0))
        ttk.Checkbutton(
            frame,
            text="直播输出（接口预留）",
            variable=live_var,
            command=apply_live,
        ).grid(row=12, column=0, columnspan=3, sticky="w", pady=(8, 4))
        background_var.trace_add("write", apply_live)
        font_color_var.trace_add("write", apply_live)
        size_var.trace_add("write", apply_live)
        width_var.trace_add("write", apply_live)
        height_var.trace_add("write", apply_live)
        ttk.Label(
            frame,
            text="修改后立即生效并自动保存",
            style="Muted.TLabel",
        ).grid(row=13, column=0, columnspan=3, sticky="w", pady=(10, 0))
        win.update_idletasks()
        self._place_settings_window()

    def close_settings(self) -> None:
        if self._settings_save_job is not None:
            try:
                self.master.after_cancel(self._settings_save_job)
            except tk.TclError:
                pass
            self._settings_save_job = None
        self._save()
        win = self.settings_window
        self.settings_window = None
        if win is not None and win.winfo_exists():
            win.destroy()

    def _save_settings_later(self) -> None:
        self._settings_save_job = None
        self._save()

    def toggle_settings(self) -> None:
        if self.settings_window is not None and self.settings_window.winfo_exists():
            self.close_settings()
        else:
            self.open_settings()

    def _place_settings_window(self) -> None:
        win = self.settings_window
        if win is None or not win.winfo_exists() or self.window is None:
            return
        win.update_idletasks()
        width = max(330, win.winfo_reqwidth())
        height = max(420, win.winfo_reqheight())
        screen_w = self.master.winfo_screenwidth()
        screen_h = self.master.winfo_screenheight()
        if self.window.winfo_ismapped():
            overlay_x = self.window.winfo_x()
            overlay_y = self.window.winfo_y()
            overlay_w = self.window.winfo_width()
            overlay_h = self.window.winfo_height()
        else:
            overlay_x, overlay_y, overlay_w, overlay_h = (
                self._compute_overlay_geometry()
            )
        x = min(
            max(0, overlay_x + overlay_w - width),
            max(0, screen_w - width),
        )
        above = overlay_y - height - 10
        if above >= 0:
            y = above
        else:
            y = min(
                max(0, overlay_y + overlay_h + 10),
                max(0, screen_h - height),
            )
        win.geometry(f"{width}x{height}+{x}+{y}")
        win.deiconify()
        win.lift()

    def _choose_color(self, variable: tk.StringVar) -> None:
        result = colorchooser.askcolor(color=variable.get(), parent=self.settings_window)
        if result[1]:
            variable.set(result[1])

    def _build_window(self) -> None:
        assert self.window is not None
        try:
            self.window.attributes("-alpha", 0.0)
        except tk.TclError:
            pass
        self.window.configure(bg=self.settings.background)
        self.window.columnconfigure(0, weight=1, uniform="subtitle_col")
        self.window.columnconfigure(1, weight=0)
        self.window.columnconfigure(2, weight=1, uniform="subtitle_col")
        self.window.rowconfigure(0, weight=1)
        self.opponent_label = tk.Label(self.window, anchor="nw", justify="left", padx=20, pady=13, bg=self.settings.background, fg="white")
        self.self_label = tk.Label(self.window, anchor="nw", justify="left", padx=20, pady=13, bg=self.settings.background, fg="white")
        self.divider = tk.Frame(self.window, width=1, bg="#8e8e93", bd=0, highlightthickness=0)

    def _render(self, update_alpha: bool = True) -> None:
        if self.window is None or not self.window.winfo_exists():
            return
        background = self.settings.background
        foreground = _blend_hex(
            background,
            self.settings.font_color,
            self.settings.font_opacity,
        )
        divider_color = _blend_hex(
            background,
            self.settings.font_color,
            self.settings.font_opacity * 0.32,
        )
        mode = self.settings.display_mode
        if mode == "both":
            column_width = max(80, (self.settings.width - 1) // 2)
        else:
            column_width = max(80, self.settings.width)
        wrap_width = max(60, column_width - 40)
        opponent_body = (
            self.opponent_translated
            if self.settings.opponent_translation_only
            and self.opponent_translated
            else self.opponent_text
        )
        opponent_text = f"对方\n{opponent_body}"
        self_text = f"我方\n{self.self_text}"
        font_size = self._fit_font_size(
            opponent_text,
            self_text,
            mode=mode,
            wrap_width=wrap_width,
            available_height=max(40, self.settings.height - 4),
        )
        font = (
            self.settings.font_family,
            font_size,
            self.settings.font_weight,
        )
        self.opponent_label.configure(
            text=opponent_text,
            font=font,
            bg=background,
            fg=foreground,
            wraplength=wrap_width,
        )
        self.self_label.configure(
            text=self_text,
            font=font,
            bg=background,
            fg=foreground,
            wraplength=wrap_width,
        )
        self.divider.configure(bg=divider_color)
        self.opponent_label.grid_remove()
        self.self_label.grid_remove()
        self.divider.grid_remove()
        if mode == "both":
            self.opponent_label.grid(
                row=0,
                column=0,
                columnspan=1,
                sticky="nsew",
            )
            self.divider.grid(row=0, column=1, sticky="ns", pady=10)
            self.self_label.grid(
                row=0,
                column=2,
                columnspan=1,
                sticky="nsew",
            )
        elif mode == "opponent":
            self.opponent_label.grid(
                row=0,
                column=0,
                columnspan=3,
                sticky="nsew",
            )
        else:
            self.self_label.grid(
                row=0,
                column=0,
                columnspan=3,
                sticky="nsew",
            )
        self.window.configure(bg=background)
        self._render_resize_handles()
        self._render_move_handle()
        if update_alpha and self._alpha_job is None:
            self.window.attributes("-alpha", self.settings.opacity)

    def _fit_font_size(
        self,
        opponent_text: str,
        self_text: str,
        *,
        mode: str,
        wrap_width: int,
        available_height: int,
    ) -> int:
        """Use the configured size as a maximum and shrink long text to fit."""

        base_size = max(10, min(32, int(self.settings.font_size)))
        for size in range(base_size, 9, -1):
            font = tkfont.Font(
                family=self.settings.font_family,
                size=size,
                weight=self.settings.font_weight,
            )
            line_height = max(1, font.metrics("linespace"))
            needed = 0
            texts = []
            if mode in {"both", "opponent"}:
                texts.append(opponent_text)
            if mode in {"both", "self"}:
                texts.append(self_text)
            for text in texts:
                lines = 0
                for paragraph in text.split("\n"):
                    width = font.measure(paragraph)
                    lines += max(1, math.ceil(width / wrap_width))
                needed = max(needed, lines * line_height + 26)
            if needed <= available_height:
                return size
        return 10

    def _compute_overlay_geometry(self) -> tuple[int, int, int, int]:
        screen_w = self.master.winfo_screenwidth()
        screen_h = self.master.winfo_screenheight()
        width = self.settings.width
        height = self.settings.height
        if self.settings.position == "custom":
            fallback_x = max(0, (screen_w - width) // 2)
            fallback_y = max(
                0, screen_h - height - self.settings.bottom_margin
            )
            x = (
                self.settings.custom_x
                if self.settings.custom_x >= 0
                else fallback_x
            )
            y = (
                self.settings.custom_y
                if self.settings.custom_y >= 0
                else fallback_y
            )
            x = max(0, min(max(0, screen_w - width), x))
            y = max(0, min(max(0, screen_h - height), y))
            return x, y, width, height
        x = max(0, (screen_w - width) // 2)
        if self.settings.position == "top-center":
            y = 48
        elif self.settings.position == "center":
            y = max(0, (screen_h - height) // 2)
        else:
            y = max(0, screen_h - height - self.settings.bottom_margin)
        return x, y, width, height

    def _position_controls(
        self, x: int, y: int, width: int, height: int
    ) -> None:
        if self.gear_window is not None and self.gear_window.winfo_exists():
            self.gear_window.geometry(
                f"32x32+{max(0, x + width - 58)}+{max(0, y + 5)}"
            )
        corner_positions = {
            "nw": (x, y),
            "ne": (x + width - 20, y),
            "sw": (x, y + height - 20),
            "se": (x + width - 20, y + height - 20),
        }
        for key, (corner_x, corner_y) in corner_positions.items():
            window = self.resize_windows.get(key)
            if window is not None and window.winfo_exists():
                window.geometry(
                    f"20x20+{max(0, corner_x)}+{max(0, corner_y)}"
                )
        if self.move_window is not None and self.move_window.winfo_exists():
            self.move_window.geometry(
                f"44x16+{max(0, x + width // 2 - 22)}+{max(0, y + 3)}"
            )
        if self.window is not None and self.window.winfo_exists():
            self.window.update_idletasks()
        self._lift_controls()

    def _lift_controls(self) -> None:
        for window in (
            self.gear_window,
            *self.resize_windows.values(),
            self.move_window,
            self.settings_window,
        ):
            if window is not None and window.winfo_exists():
                window.lift()

    def _place_window(self) -> None:
        if self.window is None or not self.window.winfo_exists():
            return
        x, y, width, height = self._compute_overlay_geometry()
        self.window.geometry(f"{width}x{height}+{x}+{y}")
        self._position_controls(x, y, width, height)

    def _show_gear(self) -> None:
        if self.gear_window is None or not self.gear_window.winfo_exists():
            self.gear_window = tk.Toplevel(self.master)
            self.gear_window.overrideredirect(True)
            self.gear_window.attributes("-topmost", True)
            try:
                self.gear_window.attributes("-alpha", 0.0)
            except tk.TclError:
                pass
            tk.Button(
                self.gear_window,
                text="⚙",
                command=self.toggle_settings,
                relief="flat",
                bg="#2c2c2e",
                fg="#ffffff",
                activebackground="#3a3a3c",
                activeforeground="#ffffff",
                bd=0,
                cursor="hand2",
                font=("Segoe UI Symbol", 14),
            ).pack(fill="both", expand=True)
        self.gear_window.deiconify()

    def _show_resize_handles(self) -> None:
        corners = (
            ("nw", "size_nw_se"),
            ("ne", "size_ne_sw"),
            ("sw", "size_ne_sw"),
            ("se", "size_nw_se"),
        )
        for key, cursor in corners:
            window = self.resize_windows.get(key)
            if window is None or not window.winfo_exists():
                window = tk.Toplevel(self.master)
                window.overrideredirect(True)
                window.attributes("-topmost", True)
                try:
                    window.attributes("-alpha", 0.0)
                except tk.TclError:
                    pass
                canvas = tk.Canvas(
                    window,
                    width=20,
                    height=20,
                    bg=self.settings.background,
                    highlightthickness=0,
                    bd=0,
                    cursor=cursor,
                )
                canvas.pack(fill="both", expand=True)
                canvas.bind(
                    "<Enter>",
                    lambda _event, corner=key: self._set_resize_hover(
                        corner, True
                    ),
                    add="+",
                )
                canvas.bind(
                    "<Leave>",
                    lambda _event, corner=key: self._set_resize_hover(
                        corner, False
                    ),
                    add="+",
                )
                canvas.bind(
                    "<ButtonPress-1>",
                    lambda event, corner=key: self._resize_start(
                        event, corner
                    ),
                    add="+",
                )
                canvas.bind(
                    "<B1-Motion>", self._resize_motion, add="+"
                )
                canvas.bind(
                    "<ButtonRelease-1>", self._resize_end, add="+"
                )
                self.resize_windows[key] = window
                self.resize_canvases[key] = canvas
            window.deiconify()
        self._render_resize_handles()

    def _set_resize_hover(self, corner: str, hovered: bool) -> None:
        if hovered:
            self._resize_hovered.add(corner)
        else:
            self._resize_hovered.discard(corner)
        self._draw_resize_corner(corner)

    def _render_resize_handles(self) -> None:
        for corner in self.resize_canvases:
            self._draw_resize_corner(corner)

    def _draw_resize_corner(self, corner: str) -> None:
        canvas = self.resize_canvases.get(corner)
        if canvas is None or not canvas.winfo_exists():
            return
        background = self.settings.background
        hovered = corner in self._resize_hovered
        canvas.configure(bg="#2c2c2e" if hovered else background)
        color = (
            "#0a84ff"
            if hovered
            else _blend_hex(
                background,
                self.settings.font_color,
                0.42 * self.settings.font_opacity,
            )
        )
        points = {
            "nw": (4, 12, 4, 4, 12, 4),
            "ne": (8, 4, 16, 4, 16, 12),
            "sw": (4, 8, 4, 16, 12, 16),
            "se": (8, 16, 16, 16, 16, 8),
        }[corner]
        canvas.delete("all")
        canvas.create_line(
            *points,
            fill=color,
            width=2 if hovered else 1,
            capstyle="round",
            joinstyle="round",
        )

    def _show_move_handle(self) -> None:
        if self.move_window is None or not self.move_window.winfo_exists():
            self.move_window = tk.Toplevel(self.master)
            self.move_window.overrideredirect(True)
            self.move_window.attributes("-topmost", True)
            try:
                self.move_window.attributes("-alpha", 0.0)
            except tk.TclError:
                pass
            self.move_canvas = tk.Canvas(
                self.move_window,
                width=44,
                height=16,
                bg="#2c2c2e",
                highlightthickness=0,
                bd=0,
                cursor="fleur",
            )
            self.move_canvas.pack(fill="both", expand=True)
            self.move_canvas.bind(
                "<Enter>",
                lambda _event: self._set_move_hover(True),
                add="+",
            )
            self.move_canvas.bind(
                "<Leave>",
                lambda _event: self._set_move_hover(False),
                add="+",
            )
            self.move_canvas.bind(
                "<ButtonPress-1>", self._move_start, add="+"
            )
            self.move_canvas.bind(
                "<B1-Motion>", self._move_motion, add="+"
            )
            self.move_canvas.bind(
                "<ButtonRelease-1>", self._move_end, add="+"
            )
        self.move_window.deiconify()
        self._render_move_handle()

    def _set_move_hover(self, hovered: bool) -> None:
        self._move_hovered = hovered
        self._render_move_handle()

    def _render_move_handle(self) -> None:
        canvas = getattr(self, "move_canvas", None)
        if canvas is None or not canvas.winfo_exists():
            return
        color = "#ffffff" if self._move_hovered else "#d1d1d6"
        canvas.delete("all")
        for y in (5, 11):
            for x in (16, 22, 28):
                canvas.create_oval(
                    x - 1.5,
                    y - 1.5,
                    x + 1.5,
                    y + 1.5,
                    fill=color,
                    outline="",
                )

    def _resize_start(self, event: tk.Event, corner: str) -> None:
        if self.window is None or not self.window.winfo_exists():
            return
        self._resize_drag = (
            int(event.x_root),
            int(event.y_root),
            self.settings.width,
            self.settings.height,
            self.window.winfo_x(),
            self.window.winfo_y(),
            corner,
        )

    def _resize_motion(self, event: tk.Event) -> None:
        if self._resize_drag is None or self.window is None:
            return
        (
            start_x,
            start_y,
            start_w,
            start_h,
            window_x,
            window_y,
            corner,
        ) = self._resize_drag
        delta_x = int(event.x_root) - start_x
        delta_y = int(event.y_root) - start_y
        if corner in {"ne", "se"}:
            new_w = max(480, min(2400, start_w + delta_x))
            new_x = window_x
        else:
            new_w = max(480, min(2400, start_w - delta_x))
            new_x = max(0, window_x + start_w - new_w)
        if corner in {"sw", "se"}:
            new_h = max(90, min(400, start_h + delta_y))
            new_y = window_y
        else:
            new_h = max(90, min(400, start_h - delta_y))
            new_y = max(0, window_y + start_h - new_h)
        self.window.geometry(f"{new_w}x{new_h}+{new_x}+{new_y}")
        self._position_controls(new_x, new_y, new_w, new_h)

    def _resize_end(self, event: tk.Event) -> None:
        if self._resize_drag is None:
            return
        (
            start_x,
            start_y,
            start_w,
            start_h,
            window_x,
            window_y,
            corner,
        ) = self._resize_drag
        self._resize_drag = None
        delta_x = int(event.x_root) - start_x
        delta_y = int(event.y_root) - start_y
        if corner in {"ne", "se"}:
            new_w = max(480, min(2400, start_w + delta_x))
            new_x = window_x
        else:
            new_w = max(480, min(2400, start_w - delta_x))
            new_x = max(0, window_x + start_w - new_w)
        if corner in {"sw", "se"}:
            new_h = max(90, min(400, start_h + delta_y))
            new_y = window_y
        else:
            new_h = max(90, min(400, start_h - delta_y))
            new_y = max(0, window_y + start_h - new_h)
        self.settings.width = new_w
        self.settings.height = new_h
        if self.settings.position == "custom":
            self.settings.custom_x = new_x
            self.settings.custom_y = new_y
        if "width" in self._settings_vars:
            self._settings_vars["width"].set(self.settings.width)
        if "height" in self._settings_vars:
            self._settings_vars["height"].set(self.settings.height)
        self._save()
        self._place_window()
        self._render()
        self._show_gear()
        self._show_resize_handles()
        self._place_settings_window()

    def _move_start(self, event: tk.Event) -> None:
        if self.window is None or not self.window.winfo_exists():
            return
        self._move_drag = (
            int(event.x_root),
            int(event.y_root),
            self.window.winfo_x(),
            self.window.winfo_y(),
        )

    def _move_motion(self, event: tk.Event) -> None:
        if self._move_drag is None or self.window is None:
            return
        start_x, start_y, window_x, window_y = self._move_drag
        screen_w = self.master.winfo_screenwidth()
        screen_h = self.master.winfo_screenheight()
        new_x = max(
            0,
            min(
                max(0, screen_w - self.settings.width),
                window_x + int(event.x_root) - start_x,
            ),
        )
        new_y = max(
            0,
            min(
                max(0, screen_h - self.settings.height),
                window_y + int(event.y_root) - start_y,
            ),
        )
        self.window.geometry(
            f"{self.settings.width}x{self.settings.height}+{new_x}+{new_y}"
        )
        self._position_controls(
            new_x,
            new_y,
            self.settings.width,
            self.settings.height,
        )

    def _move_end(self, event: tk.Event) -> None:
        if self._move_drag is None:
            return
        start_x, start_y, window_x, window_y = self._move_drag
        self._move_drag = None
        screen_w = self.master.winfo_screenwidth()
        screen_h = self.master.winfo_screenheight()
        new_x = max(
            0,
            min(
                max(0, screen_w - self.settings.width),
                window_x + int(event.x_root) - start_x,
            ),
        )
        new_y = max(
            0,
            min(
                max(0, screen_h - self.settings.height),
                window_y + int(event.y_root) - start_y,
            ),
        )
        self.settings.position = "custom"
        self.settings.custom_x = new_x
        self.settings.custom_y = new_y
        if "position" in self._settings_vars:
            self._settings_vars["position"].set(
                POSITION_LABELS["custom"]
            )
        self._save()
        self._place_window()
        self._render()
        self._place_settings_window()

    def _fade_alpha(self, target: float, duration_ms: int, done: object | None = None) -> None:
        if self._alpha_job is not None:
            try:
                self.master.after_cancel(self._alpha_job)
            except tk.TclError:
                pass
            self._alpha_job = None
        windows = [
            window
            for window in (
                self.window,
                self.gear_window,
                *self.resize_windows.values(),
                self.move_window,
            )
            if window is not None and window.winfo_exists()
        ]
        if not windows:
            if callable(done):
                done()
            return
        try:
            start = float(windows[0].attributes("-alpha"))
        except (tk.TclError, ValueError):
            start = 0.0
        started = time.monotonic()

        def tick() -> None:
            progress = min(1.0, (time.monotonic() - started) * 1000 / max(1, duration_ms))
            eased = progress * progress if target < start else 1 - (1 - progress) ** 3
            alpha = max(0.0, min(1.0, start + (target - start) * eased))
            for window in windows:
                if not window.winfo_exists():
                    continue
                try:
                    window.attributes("-alpha", alpha)
                except tk.TclError:
                    pass
            if progress < 1:
                self._alpha_job = self.master.after(16, tick)
            else:
                self._alpha_job = None
                if callable(done):
                    done()
                if target > 0:
                    self._lift_controls()

        tick()

    def _finish_hide(self) -> None:
        if self.window is not None and self.window.winfo_exists():
            self.window.withdraw()
        if self.gear_window is not None and self.gear_window.winfo_exists():
            self.gear_window.withdraw()
        for window in self.resize_windows.values():
            if window is not None and window.winfo_exists():
                window.withdraw()
        if self.move_window is not None and self.move_window.winfo_exists():
            self.move_window.withdraw()

    def _set_click_through(self) -> None:
        if sys.platform != "win32" or self.window is None:
            return
        try:
            import ctypes

            user32 = ctypes.windll.user32
            self.window.update_idletasks()
            child_hwnd = self.window.winfo_id()
            parent_hwnd = user32.GetParent(child_hwnd)
            target_hwnd = parent_hwnd or child_hwnd
            style = user32.GetWindowLongW(target_hwnd, -20)
            user32.SetWindowLongW(
                target_hwnd,
                -20,
                style | 0x80000 | 0x20,
            )
        except Exception:
            pass

    def _save(self) -> None:
        try:
            save_settings(self.settings_path, self.settings)
        except OSError:
            pass
