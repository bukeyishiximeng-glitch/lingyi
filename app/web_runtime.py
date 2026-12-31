"""Desktop WebView shell backed by the existing translation application."""

from __future__ import annotations

import copy
import ctypes
import http.server
import json
import queue
import re
import sys
import threading
import time
import tkinter as tk
from dataclasses import asdict
from dataclasses import dataclass, field
from typing import Any
from urllib.parse import urlparse

import webview

from app.gui import APP_NAME, LANGUAGES, MODEL_ROOT, PROJECT_ROOT, TRANSLATORS, TranslatorApp
from app.updater import PortableUpdater
from overlay.window import OverlaySettings, load_settings, save_settings
from virtual_audio.installer import PACKAGE_NAME, run_vb_cable_setup
from virtual_audio.routing import virtual_audio_availability


WEB_INDEX = PROJECT_ROOT / "web-demo" / "index.html"
WINDOW_ICON = WEB_INDEX.with_name("lingyi.ico")
OVERLAY_INDEX = PROJECT_ROOT / "web-demo" / "overlay.html"
OVERLAY_SETTINGS_INDEX = PROJECT_ROOT / "web-demo" / "overlay-settings.html"
OVERLAY_CONFIG = PROJECT_ROOT / "config" / "overlay.json"
VB_CABLE_PACKAGE = PROJECT_ROOT / "virtual_audio" / PACKAGE_NAME

KEY_CODES = {
    "AltLeft": (0xA4, "左 Alt"),
    "AltRight": (0xA5, "右 Alt"),
    "ControlLeft": (0xA2, "左 Ctrl"),
    "ControlRight": (0xA3, "右 Ctrl"),
    "ShiftLeft": (0xA0, "左 Shift"),
    "ShiftRight": (0xA1, "右 Shift"),
    "CapsLock": (0x14, "Caps Lock"),
    "Tab": (0x09, "Tab"),
    "Backquote": (0xC0, "`"),
    "Minus": (0xBD, "-"),
    "Equal": (0xBB, "="),
    "BracketLeft": (0xDB, "["),
    "BracketRight": (0xDD, "]"),
    "Backslash": (0xDC, "\\"),
    "Semicolon": (0xBA, ";"),
    "Quote": (0xDE, "'"),
    "Comma": (0xBC, ","),
    "Period": (0xBE, "."),
    "Slash": (0xBF, "/"),
    "Space": (0x20, "空格"),
}


class OverlayBridgeServer:
    """Loopback-only JSON bridge for the native overlay windows."""

    def __init__(
        self, controller: "DesktopController", updater: PortableUpdater | None = None
    ) -> None:
        owner = controller

        class Handler(http.server.BaseHTTPRequestHandler):
            def _headers(self, status: int, length: int) -> None:
                self.send_response(status)
                self.send_header("Content-Type", "application/json; charset=utf-8")
                self.send_header("Content-Length", str(length))
                self.send_header("Access-Control-Allow-Origin", "*")
                self.send_header("Access-Control-Allow-Headers", "Content-Type")
                self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
                self.end_headers()

            def do_OPTIONS(self) -> None:
                self._headers(204, 0)

            def do_GET(self) -> None:
                route = urlparse(self.path).path
                if route == "/app/state":
                    state = owner.get_state()
                    if updater is not None:
                        state["update"] = updater.get_status()
                elif route == "/overlay/state":
                    state = owner.get_overlay_state()
                else:
                    self._headers(404, 0)
                    return
                payload = json.dumps(
                    state,
                    ensure_ascii=False,
                ).encode("utf-8")
                self._headers(200, len(payload))
                self.wfile.write(payload)

            def do_POST(self) -> None:
                route = urlparse(self.path).path
                if route not in {"/app/command", "/overlay/command"}:
                    self._headers(404, 0)
                    return
                try:
                    length = min(1024 * 1024, int(self.headers.get("Content-Length", "0")))
                    request = json.loads(self.rfile.read(length) or b"{}")
                    action = str(request.get("action") or "")
                    payload = request.get("payload")
                    result = (
                        owner.overlay_command(action, payload)
                        if route == "/overlay/command"
                        else owner.command(
                            action,
                            payload,
                            wait=bool(request.get("wait", True)),
                        )
                    )
                except Exception as exc:
                    result = {"ok": False, "error": str(exc)}
                payload = json.dumps(result, ensure_ascii=False).encode("utf-8")
                self._headers(200, len(payload))
                self.wfile.write(payload)

            def log_message(self, _format: str, *args: Any) -> None:
                return

        self._server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self._thread = threading.Thread(
            target=self._server.serve_forever,
            name="lingyi-overlay-http",
            daemon=True,
        )

    @property
    def base_url(self) -> str:
        host, port = self._server.server_address
        return f"http://{host}:{port}"

    def start(self) -> None:
        self._thread.start()

    def close(self) -> None:
        self._server.shutdown()
        self._server.server_close()


@dataclass
class _Command:
    action: str
    payload: Any
    wait: bool = True
    done: threading.Event = field(default_factory=threading.Event)
    result: dict[str, Any] | None = None


class WebOverlayProxy:
    """Drop-in replacement for the legacy Tk SubtitleOverlay."""

    def __init__(self, controller: "DesktopController", master: tk.Misc) -> None:
        self._controller = controller
        self._controller.set_overlay_screen(
            max(1024, int(master.winfo_screenwidth())),
            max(720, int(master.winfo_screenheight())),
        )

    def show(
        self,
        text: str = "等待语音...",
        *,
        self_text: str | None = None,
    ) -> None:
        self._controller.overlay_show(text, self_text)

    def hide(self) -> None:
        self._controller.overlay_hide()

    def update_opponent(self, original: str, translated: str) -> None:
        self._controller.overlay_update_opponent(original, translated)

    def update_self(self, original: str, translated: str) -> None:
        self._controller.overlay_update_self(original, translated)

    def update_self_original(self, original: str) -> None:
        self._controller.overlay_update_self_original(original)

    def update_text(self, original: str, translated: str) -> None:
        self.update_opponent(original, translated)

    def open_settings(self) -> None:
        self._controller.overlay_open_settings()

    def close_settings(self) -> None:
        self._controller.overlay_close_settings()

    def close(self) -> None:
        self._controller.overlay_close()


class DesktopController:
    """Runs the proven Tk backend hidden and exposes a small state/command API."""

    def __init__(self) -> None:
        self._commands: queue.Queue[_Command] = queue.Queue()
        self._state: dict[str, Any] = {
            "ready": False,
            "error": "",
            "running": False,
            "paused": False,
            "status": "正在启动本地服务…",
        }
        self._ready = threading.Event()
        self._overlay_lock = threading.RLock()
        self._overlay_window: Any = None
        self._overlay_settings_window: Any = None
        self._overlay_settings = load_settings(OVERLAY_CONFIG)
        self._overlay_visible = False
        self._overlay_settings_visible = False
        self._overlay_text = "等待语音..."
        self._opponent_original = ""
        self._opponent_translated = "等待语音..."
        self._self_original = ""
        self._self_translated = "等待对方语音..."
        self._screen_size = (1536, 960)
        self._overlay_rect = self._computed_overlay_rect()
        self._hit_regions: list[dict[str, float]] = []
        self._interaction_lock = False
        self._drag_state: tuple[int, int, int, int] | None = None
        self._resize_state: tuple[str, int, int, int, int, int, int] | None = None
        self._overlay_handle: int | None = None
        self._settings_handle: int | None = None
        self._transparent_hit = None
        self._thread = threading.Thread(
            target=self._run_tk,
            name="lingyi-backend",
            daemon=True,
        )

    def start(self) -> None:
        self._thread.start()
        if not self._ready.wait(timeout=20):
            raise RuntimeError("本地语音服务启动超时")
        if not self._state.get("ready"):
            raise RuntimeError(str(self._state.get("error") or "本地语音服务启动失败"))

    def shutdown(self) -> None:
        if self._thread.is_alive():
            self.command("shutdown", None, wait=False)
            self._thread.join()

    def get_state(self) -> dict[str, Any]:
        return copy.deepcopy(self._state)

    def command(
        self,
        action: str,
        payload: Any = None,
        *,
        wait: bool = True,
    ) -> dict[str, Any]:
        command = _Command(action=str(action), payload=payload, wait=wait)
        self._commands.put(command)
        if not wait:
            return {"ok": True, "queued": True}
        if not command.done.wait(timeout=12):
            return {"ok": False, "error": "操作等待超时"}
        return command.result or {"ok": True}

    # ---------- WebView subtitle overlay ----------

    def set_overlay_screen(self, width: int, height: int) -> None:
        with self._overlay_lock:
            self._screen_size = (int(width), int(height))
            if self._overlay_settings.position != "custom":
                self._overlay_rect = self._computed_overlay_rect()

    def _computed_overlay_rect(self) -> tuple[int, int, int, int]:
        settings = self._overlay_settings
        screen_w, screen_h = self._screen_size
        width = max(360, min(screen_w, int(settings.width)))
        height = max(82, min(420, int(settings.height)))
        if settings.position == "top-center":
            x, y = (screen_w - width) // 2, 0
        elif settings.position == "center":
            x, y = (screen_w - width) // 2, (screen_h - height) // 2
        elif settings.position == "custom":
            x = max(0, min(screen_w - width, int(settings.custom_x)))
            y = max(0, min(screen_h - height, int(settings.custom_y)))
        else:
            x = (screen_w - width) // 2
            y = max(0, screen_h - int(settings.bottom_margin) - height)
        return x, y, width, height

    def attach_overlay_windows(self, overlay_window: Any, settings_window: Any) -> None:
        with self._overlay_lock:
            self._overlay_window = overlay_window
            self._overlay_settings_window = settings_window

    def after_windows_started(self) -> None:
        def initialize_overlay_native() -> None:
            for _ in range(100):
                if (
                    self._overlay_window is not None
                    and self._overlay_window.native is not None
                    and self._overlay_settings_window is not None
                    and self._overlay_settings_window.native is not None
                ):
                    break
                time.sleep(0.1)
            self._overlay_handle = self._window_handle(self._overlay_window)
            self._settings_handle = self._window_handle(
                self._overlay_settings_window
            )
            # pywebview raises the windows once after creating them. Hide ours
            # after that initial show, while keeping the main window visible.
            time.sleep(0.9)
            if not self._overlay_visible:
                self._native_set_window(
                    self._overlay_handle,
                    visible=False,
                )
            if not self._overlay_settings_visible:
                self._native_set_window(
                    self._settings_handle,
                    visible=False,
                )
            if self._overlay_handle:
                self._overlay_hit_test_loop()

        threading.Thread(
            target=initialize_overlay_native,
            name="lingyi-overlay-native-init",
            daemon=True,
        ).start()

    def schedule_initial_overlay_hide(self) -> None:
        """Wait for native handles independently of pywebview's start callback."""

        def worker() -> None:
            for _ in range(80):
                overlay = self._overlay_window
                settings = self._overlay_settings_window
                if (
                    overlay is not None
                    and settings is not None
                    and getattr(overlay, "native", None) is not None
                    and getattr(settings, "native", None) is not None
                ):
                    break
                time.sleep(0.1)
            self._overlay_handle = self._window_handle(self._overlay_window)
            self._settings_handle = self._window_handle(
                self._overlay_settings_window
            )
            time.sleep(1.2)
            if not self._overlay_visible:
                self._native_set_window(self._overlay_handle, visible=False)
            if not self._overlay_settings_visible:
                self._native_set_window(self._settings_handle, visible=False)

        threading.Thread(
            target=worker,
            name="lingyi-overlay-initial-visibility",
            daemon=True,
        ).start()

    @staticmethod
    def _window_handle(window: Any) -> int | None:
        try:
            native = window.native
            handle = getattr(native, "Handle", None)
            if callable(handle):
                handle = handle()
            if handle is None:
                handle = getattr(native, "handle", None)
            if hasattr(handle, "ToInt64"):
                return int(handle.ToInt64())
            return int(handle) if handle is not None else None
        except Exception:
            return None

    @staticmethod
    def _native_set_window(
        handle: int | None,
        *,
        visible: bool,
        rect: tuple[int, int, int, int] | None = None,
        activate: bool = False,
    ) -> None:
        if not handle or sys.platform != "win32":
            return
        try:
            user32 = ctypes.windll.user32
            if rect is not None:
                x, y, width, height = rect
                flags = 0x0004 | 0x0040 | (0 if activate else 0x0010)
                user32.SetWindowPos(
                    ctypes.c_void_p(handle),
                    ctypes.c_void_p(-1 if visible else -2),
                    int(x),
                    int(y),
                    int(width),
                    int(height),
                    flags,
                )
            if visible:
                shown = user32.ShowWindow(ctypes.c_void_p(handle), 5 if activate else 4)
                if activate:
                    user32.SetForegroundWindow(ctypes.c_void_p(handle))
            else:
                shown = user32.ShowWindow(ctypes.c_void_p(handle), 0)
        except Exception:
            pass

    def get_overlay_state(self) -> dict[str, Any]:
        with self._overlay_lock:
            return {
                "visible": self._overlay_visible,
                "settingsVisible": self._overlay_settings_visible,
                "settings": asdict(self._overlay_settings),
                "opponentText": self._overlay_text,
                "opponentOriginal": self._opponent_original,
                "opponentTranslated": self._opponent_translated,
                "selfText": self._self_translated,
                "selfOriginal": self._self_original,
                "selfTranslated": self._self_translated,
                "rect": {
                    "x": self._overlay_rect[0],
                    "y": self._overlay_rect[1],
                    "width": self._overlay_rect[2],
                    "height": self._overlay_rect[3],
                },
                "clickThrough": self._transparent_hit,
                "interactionLocked": self._interaction_lock,
            }

    def overlay_show(self, text: str, self_text: str | None = None) -> None:
        with self._overlay_lock:
            self._overlay_text = str(text)
            self._opponent_original = ""
            self._opponent_translated = str(text)
            if self_text is not None:
                self._self_original = ""
                self._self_translated = str(self_text)
            self._overlay_visible = True
            window = self._overlay_window
            rect = self._overlay_rect
        if window is not None:
            try:
                window.resize(rect[2], rect[3])
                window.move(rect[0], rect[1])
                window.show()
            except Exception:
                pass
            self._native_set_window(
                self._overlay_handle,
                visible=True,
                rect=rect,
                activate=False,
            )

    def overlay_hide(self) -> None:
        with self._overlay_lock:
            self._overlay_visible = False
            self._overlay_settings_visible = False
            window = self._overlay_window
            settings = self._overlay_settings_window
        for target in (settings, window):
            if target is not None:
                try:
                    target.move(-10000, -10000)
                    target.hide()
                except Exception:
                    pass
                self._native_set_window(self._window_handle(target), visible=False)

    def overlay_update_opponent(self, original: str, translated: str) -> None:
        with self._overlay_lock:
            self._opponent_original = str(original)
            self._opponent_translated = str(translated)
            self._overlay_text = f"{original}\n{translated}"

    def overlay_update_self(self, original: str, translated: str) -> None:
        with self._overlay_lock:
            self._self_original = str(original)
            self._self_translated = str(translated)

    def overlay_update_self_original(self, original: str) -> None:
        with self._overlay_lock:
            self._self_original = str(original)
            self._self_translated = ""

    def overlay_open_settings(self) -> None:
        with self._overlay_lock:
            self._overlay_settings_visible = True
            window = self._overlay_settings_window
            x, y, width, _height = self._overlay_rect
        if window is None:
            return
        panel_w, panel_h = 438, 610
        screen_w, screen_h = self._screen_size
        panel_x = max(0, min(screen_w - panel_w, x + width - panel_w))
        above = y - panel_h - 10
        panel_y = above if above >= 0 else min(screen_h - panel_h, y + 10)
        panel_y = max(0, panel_y)
        self._native_set_window(
            self._settings_handle or self._window_handle(window),
            visible=True,
            rect=(panel_x, panel_y, panel_w, panel_h),
            activate=True,
        )
        try:
            window.resize(panel_w, panel_h)
            window.move(panel_x, panel_y)
            window.show()
        except Exception:
            pass

    def overlay_close_settings(self) -> None:
        with self._overlay_lock:
            self._overlay_settings_visible = False
            window = self._overlay_settings_window
        if window is not None:
            try:
                window.move(-10000, -10000)
                window.hide()
            except Exception:
                pass
            self._native_set_window(
                self._settings_handle or self._window_handle(window),
                visible=False,
            )

    def overlay_close(self) -> None:
        self.overlay_hide()

    def _save_overlay_settings(self) -> None:
        try:
            save_settings(OVERLAY_CONFIG, self._overlay_settings)
        except OSError:
            pass

    def _apply_overlay_geometry(self) -> None:
        rect = self._overlay_rect
        window = self._overlay_window
        if window is not None:
            try:
                window.resize(rect[2], rect[3])
                window.move(rect[0], rect[1])
            except Exception:
                pass
            self._native_set_window(
                self._overlay_handle or self._window_handle(window),
                visible=self._overlay_visible,
                rect=rect,
                activate=False,
            )

    def _update_overlay_setting(self, key: str, value: Any) -> dict[str, Any]:
        allowed = set(OverlaySettings.__dataclass_fields__)
        if key not in allowed:
            return {"ok": False, "error": "未知悬浮字幕设置"}
        current = getattr(self._overlay_settings, key)
        try:
            if isinstance(current, bool):
                converted: Any = bool(value)
            elif isinstance(current, int):
                converted = int(value)
            elif isinstance(current, float):
                converted = float(value)
            else:
                converted = str(value)
        except (TypeError, ValueError):
            return {"ok": False, "error": "设置值格式不正确"}
        if key in {"background", "font_color"} and not re.fullmatch(
            r"#[0-9a-fA-F]{6}", converted
        ):
            return {"ok": False, "error": "颜色必须使用 #RRGGBB 格式"}
        if key in {"opacity", "font_opacity"}:
            converted = max(0.2, min(1.0, float(converted)))
        elif key == "font_size":
            converted = max(10, min(32, int(converted)))
        elif key == "width":
            converted = max(360, min(self._screen_size[0], int(converted)))
        elif key == "height":
            converted = max(82, min(420, int(converted)))
        elif key == "bottom_margin":
            converted = max(0, min(self._screen_size[1], int(converted)))
        elif key == "font_weight" and converted not in {"normal", "bold"}:
            return {"ok": False, "error": "不支持的字体粗细"}
        elif key == "display_mode" and converted not in {"both", "opponent", "self"}:
            return {"ok": False, "error": "不支持的显示范围"}
        elif key == "position" and converted not in {
            "bottom-center",
            "top-center",
            "center",
            "custom",
        }:
            return {"ok": False, "error": "不支持的位置"}
        setattr(self._overlay_settings, key, converted)
        if key == "width" or key == "height" or key == "position":
            self._overlay_rect = self._computed_overlay_rect()
            self._apply_overlay_geometry()
        self._save_overlay_settings()
        return {"ok": True}

    def overlay_command(self, action: str, payload: Any = None) -> dict[str, Any]:
        data = payload if isinstance(payload, dict) else {}
        with self._overlay_lock:
            if action == "set_hit_regions":
                regions = data.get("regions")
                if isinstance(regions, list):
                    self._hit_regions = [
                        {
                            "x": float(item.get("x", 0)),
                            "y": float(item.get("y", 0)),
                            "width": float(item.get("width", 0)),
                            "height": float(item.get("height", 0)),
                        }
                        for item in regions
                        if isinstance(item, dict)
                    ]
                return {"ok": True}
            if action == "open_settings":
                pass
            elif action == "close_settings":
                pass
            elif action == "drag_start":
                self._interaction_lock = True
                x, y, _width, _height = self._overlay_rect
                self._drag_state = (
                    int(float(data.get("screenX", 0))),
                    int(float(data.get("screenY", 0))),
                    x,
                    y,
                )
                return {"ok": True}
            elif action == "drag_move":
                if self._drag_state is not None:
                    sx, sy, ox, oy = self._drag_state
                    dx = int(float(data.get("screenX", sx))) - sx
                    dy = int(float(data.get("screenY", sy))) - sy
                    _x, _y, width, height = self._overlay_rect
                    nx = max(0, min(self._screen_size[0] - width, ox + dx))
                    ny = max(0, min(self._screen_size[1] - height, oy + dy))
                    self._overlay_rect = (nx, ny, width, height)
                    self._apply_overlay_geometry()
                return {"ok": True}
            elif action == "drag_end":
                self._interaction_lock = False
                self._drag_state = None
                self._overlay_settings.position = "custom"
                self._overlay_settings.custom_x = self._overlay_rect[0]
                self._overlay_settings.custom_y = self._overlay_rect[1]
                self._save_overlay_settings()
                return {"ok": True}
            elif action == "resize_start":
                self._interaction_lock = True
                corner = str(data.get("corner") or "se")
                x, y, width, height = self._overlay_rect
                self._resize_state = (
                    corner,
                    int(float(data.get("screenX", 0))),
                    int(float(data.get("screenY", 0))),
                    x,
                    y,
                    width,
                    height,
                )
                return {"ok": True}
            elif action == "resize_move":
                if self._resize_state is not None:
                    corner, sx, sy, x, y, width, height = self._resize_state
                    dx = int(float(data.get("screenX", sx))) - sx
                    dy = int(float(data.get("screenY", sy))) - sy
                    new_w = max(360, min(self._screen_size[0], width + (dx if "e" in corner else -dx)))
                    new_h = max(82, min(420, height + (dy if "s" in corner else -dy)))
                    new_x = x + (width - new_w) if "w" in corner else x
                    new_y = y + (height - new_h) if "n" in corner else y
                    new_x = max(0, min(self._screen_size[0] - new_w, new_x))
                    new_y = max(0, min(self._screen_size[1] - new_h, new_y))
                    self._overlay_rect = (new_x, new_y, new_w, new_h)
                    self._apply_overlay_geometry()
                return {"ok": True}
            elif action == "resize_end":
                self._interaction_lock = False
                self._resize_state = None
                x, y, width, height = self._overlay_rect
                self._overlay_settings.position = "custom"
                self._overlay_settings.custom_x = x
                self._overlay_settings.custom_y = y
                self._overlay_settings.width = width
                self._overlay_settings.height = height
                self._save_overlay_settings()
                return {"ok": True}
            elif action == "set_setting":
                return self._update_overlay_setting(
                    str(data.get("key") or ""),
                    data.get("value"),
                )
            else:
                return {"ok": False, "error": f"未知浮窗操作：{action}"}
        if action == "open_settings":
            self.overlay_open_settings()
        elif action == "close_settings":
            self.overlay_close_settings()
        return {"ok": True}

    def _set_overlay_click_through(self, enabled: bool) -> None:
        if self._overlay_handle is None or self._transparent_hit == enabled:
            return
        try:
            user32 = ctypes.windll.user32
            get_style = getattr(user32, "GetWindowLongPtrW", user32.GetWindowLongW)
            set_style = getattr(user32, "SetWindowLongPtrW", user32.SetWindowLongW)
            get_style.argtypes = [ctypes.c_void_p, ctypes.c_int]
            get_style.restype = ctypes.c_ssize_t
            set_style.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.c_ssize_t]
            set_style.restype = ctypes.c_ssize_t
            style = int(get_style(self._overlay_handle, -20))
            style |= 0x00080000
            style = style | 0x00000020 if enabled else style & ~0x00000020
            set_style(self._overlay_handle, -20, style)
            self._transparent_hit = enabled
        except Exception:
            pass

    def _overlay_hit_test_loop(self) -> None:
        if sys.platform != "win32":
            return

        class _Point(ctypes.Structure):
            _fields_ = [("x", ctypes.c_long), ("y", ctypes.c_long)]

        user32 = ctypes.windll.user32
        while self._overlay_handle is not None and self._overlay_window is not None:
            time.sleep(0.025)
            with self._overlay_lock:
                visible = self._overlay_visible
                locked = self._interaction_lock
                x, y, width, height = self._overlay_rect
                regions = list(self._hit_regions)
            if not visible:
                continue
            point = _Point()
            if not user32.GetCursorPos(ctypes.byref(point)):
                continue
            local_x = int(point.x) - x
            local_y = int(point.y) - y
            over_control = any(
                region["x"] <= local_x <= region["x"] + region["width"]
                and region["y"] <= local_y <= region["y"] + region["height"]
                for region in regions
            )
            self._set_overlay_click_through(not locked and not over_control)

    # ---------- Tk backend ----------

    def _run_tk(self) -> None:
        app: TranslatorApp | None = None
        try:
            root = tk.Tk()
            root.withdraw()
            app = TranslatorApp(
                root,
                overlay_factory=lambda master: WebOverlayProxy(self, master),
            )
            root.withdraw()
            started_at = time.monotonic()
            last_snapshot = 0.0

            def poll() -> None:
                nonlocal last_snapshot
                shutdown = False
                while True:
                    try:
                        item = self._commands.get_nowait()
                    except queue.Empty:
                        break
                    if item.action == "shutdown":
                        item.result = {"ok": True}
                    else:
                        try:
                            item.result = self._apply_command(app, item.action, item.payload)
                        except Exception as exc:
                            item.result = {"ok": False, "error": str(exc)}
                    item.done.set()
                    if item.action == "shutdown":
                        shutdown = True
                        break
                now = time.monotonic()
                if now - last_snapshot >= 0.12:
                    self._state = self._snapshot(app)
                    last_snapshot = now
                if shutdown:
                    app.on_close()
                    return
                root.after(24, poll)

            self._state = self._snapshot(app)
            self._ready.set()
            root.after(24, poll)
            root.mainloop()
        except Exception as exc:
            self._state = {
                "ready": False,
                "error": f"本地语音服务启动失败：{exc}",
                "running": False,
                "paused": False,
                "status": "启动失败",
            }
            self._ready.set()

    def _snapshot(self, app: TranslatorApp) -> dict[str, Any]:
        applied_voice = app._voice_ids.get("unified")
        applied_label = app._voice_id_to_label.get(
            applied_voice, "系统语音（按语言自动）"
        )
        pending_label = app._voice_id_to_label.get(
            app._pending_voice_id, applied_label
        )
        try:
            history = [
                dict(session)
                for session in reversed(app.history_store.list_sessions())
            ]
        except Exception:
            history = []
        from pipeline.voices import EXTRA_VOICE_PACKS, is_voice_pack_installed

        packs = [
            {
                "id": pack.id,
                "title": pack.title,
                "description": pack.description,
                "license": pack.license,
                "sourceUrl": pack.source_url,
                "installed": is_voice_pack_installed(pack),
            }
            for pack in EXTRA_VOICE_PACKS.values()
        ]
        virtual_route_ready, vb_cable_detected = virtual_audio_availability(
            app.virtual_input_map, app.mic_map
        )
        return {
            "ready": True,
            "error": "",
            "running": bool(app.running),
            "paused": bool(app.paused),
            "status": app.status_label.cget("text"),
            "statusSerial": getattr(app, "_ui_status_serial", 0),
            "mineLanguage": app.my_lang_var.get(),
            "otherLanguage": app.other_lang_var.get(),
            "languageOptions": list(LANGUAGES),
            "opponentEnabled": bool(app.opponent_var.get()),
            "opponentSubtitles": bool(app.opponent_overlay_var.get()),
            "opponentTts": bool(app.opponent_tts_var.get()),
            "sourceMode": app.source_mode_var.get(),
            "sourceLabel": app.source_var.get(),
            "sourceSummary": app.source_summary_label.cget("text"),
            "sources": [
                {"label": f"{source.label} (pid {source.pid})", "name": source.label}
                for source in app._discovered_sources
                if getattr(source, "pid", None) is not None
            ],
            "overlay": bool(app.overlay_var.get()),
            "selfSubtitles": bool(app.self_overlay_var.get()),
            "selfTts": bool(app.self_tts_var.get()),
            "pttKey": app.ptt_key_name,
            "micStatus": app.mic_test_status_label.cget("text"),
            "micTesting": bool(app._mic_test_running),
            "micLevel": float(app._mic_level),
            "voice": {
                "appliedId": applied_voice,
                "appliedLabel": applied_label,
                "pendingId": app._pending_voice_id,
                "pendingLabel": pending_label,
                "byLanguage": dict(app._voices_by_language),
                "resolvedByLanguage": {
                    code: app._voice_id_for_language(code)
                    for code in ("zh", "en", "ja", "ko", "ru")
                },
                "choices": [
                    {"id": voice_id, "label": label}
                    for voice_id, label in app._voice_choices
                ],
                "previewStatus": (
                    app.voice_library_preview_status.cget("text")
                    if hasattr(app, "voice_library_preview_status")
                    else ""
                ),
                "packs": packs,
                "importing": bool(app._voice_importing),
            },
            "devices": {
                "mic": list(app.mic_map),
                "micSelected": app.mic_source_var.get(),
                "output": list(app.output_device_map),
                "outputSelected": app.output_device_var.get(),
                "virtual": list(app.virtual_output_map),
                "virtualSelected": app.virtual_output_var.get(),
                "matchedInput": app.virtual_input_map.get(
                    app.virtual_output_var.get(), ""
                ),
                "virtualRouteReady": virtual_route_ready,
                "vbCableDetected": vb_cable_detected,
            },
            "settings": {
                "translator": app.translator_var.get(),
                "translatorOptions": list(TRANSLATORS),
                "fallback": bool(app.fallback_var.get()),
                "hasBaiduKey": bool(str(app.user_settings.get("baidu_api_key") or "").strip()),
                "hasBaiduSecret": bool(str(app.user_settings.get("baidu_secret_key") or "").strip()),
                "hasVolcKey": bool(str(app.user_settings.get("volc_api_key") or "").strip()),
                "apiStatus": (
                    app.api_status_label.cget("text")
                    if hasattr(app, "api_status_label")
                    else ""
                ),
            },
            "modelDevice": app.model_device_label.cget("text"),
            "glossary": app.glossary_store.snapshot(),
            "messages": list(getattr(app, "ui_messages", [])),
            "history": history,
            "timestamp": time.time(),
        }

    def _apply_command(
        self,
        app: TranslatorApp,
        action: str,
        payload: Any,
    ) -> dict[str, Any]:
        data = payload if isinstance(payload, dict) else {}
        if action == "start":
            app.start_session()
        elif action == "stop":
            app.stop_session()
        elif action == "set_paused":
            want_paused = bool(data.get("paused"))
            if app.running and app.paused != want_paused:
                app.toggle_pause()
        elif action == "set_language":
            target = data.get("target")
            value = str(data.get("value") or "")
            if value not in LANGUAGES:
                return {"ok": False, "error": "不支持的语言"}
            variable = app.my_lang_var if target == "mine" else app.other_lang_var
            variable.set(value)
        elif action == "set_opponent_enabled":
            app.opponent_var.set(bool(data.get("value")))
        elif action == "set_opponent_subtitles":
            app.opponent_overlay_var.set(bool(data.get("value")))
        elif action == "set_opponent_tts":
            app.opponent_tts_var.set(bool(data.get("value")))
            app._on_tts_toggle()
        elif action == "set_source_mode":
            mode = str(data.get("mode") or "system")
            if mode == "system":
                app.source_mode_var.set("system")
                app.source_var.set("全部声音（系统默认输出）")
            else:
                label = str(data.get("label") or "")
                if label not in app.source_map:
                    return {"ok": False, "error": "请选择要采集的应用"}
                app.source_mode_var.set("application")
                app.source_var.set(label)
            app._on_source_mode_change()
        elif action == "set_overlay":
            app.overlay_var.set(bool(data.get("value")))
            app._on_overlay_toggle()
        elif action == "set_self_subtitles":
            app.self_overlay_var.set(bool(data.get("value")))
        elif action in {"set_direction", "set_self_tts"}:
            if action == "set_direction":
                mode = data.get("mode")
                if mode not in ("both", "opponent"):
                    return {"ok": False, "error": "不支持的翻译方向"}
                app.opponent_var.set(True)
                self_tts = mode == "both"
            else:
                self_tts = bool(data.get("value"))
            if self_tts != app.self_tts_var.get():
                app.self_tts_var.set(self_tts)
                app._on_self_tts_toggle()
        elif action == "set_ptt_key":
            vk, name = self._key_from_event(data)
            if not vk:
                return {"ok": False, "error": "这个按键暂不支持，请换一个按键"}
            app.ptt_key_vk = vk
            app.ptt_key_name = name
            app.ptt_key_var.set(name)
            app.user_settings["ptt_key_vk"] = vk
            app.user_settings["ptt_key_name"] = name
            app._save_user_settings()
            app._refresh_ptt_hint()
            app._set_status(f"已设置我方说话按键：{name}")
        elif action == "clear_ptt_key":
            app._clear_ptt_key()
        elif action == "toggle_mic_test":
            app._toggle_mic_test()
        elif action == "set_mic_device":
            value = str(data.get("value") or "")
            if value in app.mic_map:
                app.mic_source_var.set(value)
                app._remember_device_settings()
        elif action == "set_output_device":
            value = str(data.get("value") or "")
            if value in app.output_device_map:
                app.output_device_var.set(value)
                app._on_output_device_changed()
        elif action == "set_virtual_device":
            value = str(data.get("value") or "")
            if value in app.virtual_output_map:
                app.virtual_output_var.set(value)
                app._on_virtual_output_changed()
        elif action == "test_virtual_output":
            app._test_virtual_output()
        elif action == "preview_overlay":
            app._show_overlay_preview()
        elif action == "hide_overlay":
            app.overlay.hide()
        elif action == "select_voice":
            voice_id = str(data.get("id") or "")
            if voice_id in app._voice_id_to_label:
                app._pending_voice_id = voice_id
                app._update_voice_selection_ui()
                app._set_preview_button_text(
                    f"已选择：{app._voice_id_to_label[voice_id]}（未确认）"
                )
        elif action == "preview_voice":
            voice_id = str(data.get("id") or "") or app._pending_voice_id
            preview_lang = str(data.get("language") or "") or None
            app._preview_voice(voice_id, preview_language=preview_lang)
        elif action == "apply_voice":
            raw_langs = data.get("languages")
            voice_id = str(data.get("id") or "") or app._pending_voice_id
            if isinstance(raw_langs, list) and voice_id:
                applied_any = False
                for item in raw_langs:
                    lang_code = str(item or "").strip().lower()
                    if lang_code in {"zh", "en", "ja", "ko", "ru"}:
                        applied_any = app._set_language_voice(lang_code, voice_id) or applied_any
                if applied_any:
                    app._set_preview_button_text(
                        f"已将 {app._voice_id_to_label.get(voice_id, voice_id)} 设为多语通用输出音色"
                    )
            else:
                target_lang = str(data.get("language") or "").strip().lower()
                if target_lang in {"zh", "en", "ja", "ko", "ru"} and voice_id:
                    app._set_language_voice(target_lang, voice_id)
                else:
                    app._confirm_library_voice()
        elif action == "download_voice_pack":
            app._download_voice_pack(str(data.get("id") or ""))
        elif action == "import_voice_pack":
            app.root.after(20, app._import_voice_pack)
            return {"ok": True, "queued": True}
        elif action == "set_fallback":
            app.fallback_var.set(bool(data.get("value")))
        elif action == "set_translator":
            value = str(data.get("value") or "")
            if value not in TRANSLATORS:
                return {"ok": False, "error": "不支持的翻译服务"}
            app.translator_var.set(value)
            app._on_translator_changed()
        elif action == "open_external_url":
            url = str(data.get("url") or "").strip()
            allowed_urls = {
                "https://console.bce.baidu.com/ai/#/ai/mt/overview/index",
                "https://console.volcengine.com/speech/app",
            }
            if url not in allowed_urls:
                return {"ok": False, "error": "不支持的外部链接"}
            app._open_external_url(url)
            return {"ok": True}
        elif action == "save_api_settings":
            for key, variable in (
                ("baidu_api_key", app.baidu_api_key_var),
                ("baidu_secret_key", app.baidu_secret_key_var),
                ("volc_api_key", app.volc_api_key_var),
            ):
                if key in data and data[key] not in (None, ""):
                    variable.set(str(data[key]))
            app._save_api_settings()
            status = (
                app.api_status_label.cget("text")
                if hasattr(app, "api_status_label")
                else ""
            )
            return {
                "ok": "已保存" in status or "本地 Argos" in status,
                "message": status,
            }
        elif action == "refresh_devices":
            app._refresh_sources()
            app._refresh_microphones()
            app._refresh_output_devices()
            virtual_route_ready, vb_cable_detected = virtual_audio_availability(
                app.virtual_input_map, app.mic_map
            )
            return {
                "ok": True,
                "virtualRouteReady": virtual_route_ready,
                "vbCableDetected": vb_cable_detected,
            }
        elif action == "open_settings_docs":
            return {"ok": True, "message": "虚拟声卡需在系统中安装，应用只负责选择设备。"}
        elif action.startswith("glossary_"):
            return self._apply_glossary_command(app, action, data)
        else:
            return {"ok": False, "error": f"未知操作：{action}"}
        app.root.update_idletasks()
        return {"ok": True}

    @staticmethod
    def _parse_bool_arg(
        data: dict[str, Any],
        key: str,
        default: bool,
        *,
        fallback_key: str | None = None,
    ) -> bool:
        """严格校验布尔参数，拒绝字符串/数字隐式转换。"""

        if key in data:
            val = data[key]
        elif fallback_key is not None and fallback_key in data:
            val = data[fallback_key]
        else:
            return default
        if not isinstance(val, bool):
            raise ValueError("参数类型无效")
        return val

    def _apply_glossary_command(
        self,
        app: TranslatorApp,
        action: str,
        data: dict[str, Any],
    ) -> dict[str, Any]:
        """处理术语库管理与实时预览相关命令，统一捕获异常并返回中文提示。"""

        store = app.glossary_store
        max_preview_len = 1000
        try:
            if action == "glossary_list":
                include_builtin = self._parse_bool_arg(data, "include_builtin", True)
                entries = store.list_entries(
                    category=str(data.get("category") or ""),
                    query=str(data.get("query") or ""),
                    from_code=str(data.get("from_code") or ""),
                    to_code=str(data.get("to_code") or ""),
                    include_builtin=include_builtin,
                )
                return {
                    "ok": True,
                    "entries": entries,
                    "snapshot": store.snapshot(),
                }
            if action == "glossary_set_enabled":
                enabled = self._parse_bool_arg(
                    data, "enabled", True, fallback_key="value"
                )
                store.set_enabled(enabled)
                return {"ok": True, "snapshot": store.snapshot()}
            if action == "glossary_set_categories":
                categories = data.get("categories")
                if not isinstance(categories, list):
                    return {"ok": False, "error": "分类参数必须为列表"}
                store.set_enabled_categories(categories)
                return {"ok": True, "snapshot": store.snapshot()}
            if action == "glossary_upsert":
                entry = data.get("entry")
                if not isinstance(entry, dict):
                    return {"ok": False, "error": "术语词条数据格式无效"}
                raw_prev = data.get("previous_key")
                previous_key: tuple[str, str, str] | None = None
                if raw_prev is not None:
                    if not isinstance(raw_prev, dict):
                        return {"ok": False, "error": "previous_key 参数格式无效"}
                    previous_key = (
                        str(raw_prev.get("from_code") or ""),
                        str(raw_prev.get("to_code") or ""),
                        str(raw_prev.get("source") or ""),
                    )
                saved = store.upsert_custom_entry(entry, previous_key=previous_key)
                return {
                    "ok": True,
                    "entry": saved.to_dict(),
                    "snapshot": store.snapshot(),
                }
            if action == "glossary_delete":
                from_code = str(data.get("from_code") or "")
                to_code = str(data.get("to_code") or "")
                source = str(data.get("source") or "")
                deleted = store.delete_custom_entry(from_code, to_code, source)
                if not deleted:
                    return {"ok": False, "error": "未找到对应的自定义术语词条"}
                return {
                    "ok": True,
                    "deleted": True,
                    "snapshot": store.snapshot(),
                }
            if action == "glossary_import":
                import_payload = data.get("payload")
                if not isinstance(import_payload, dict):
                    return {"ok": False, "error": "导入内容必须是有效的 JSON 对象"}
                replace_custom = self._parse_bool_arg(data, "replace_custom", False)
                stats = store.import_payload(
                    import_payload, replace_custom=replace_custom
                )
                return {
                    "ok": True,
                    "stats": stats,
                    "snapshot": store.snapshot(),
                }
            if action == "glossary_export":
                include_builtin = self._parse_bool_arg(data, "include_builtin", False)
                exported = store.export_payload(include_builtin=include_builtin)
                return {"ok": True, "payload": exported}
            if action == "glossary_preview":
                raw_text = data.get("text", "")
                if not isinstance(raw_text, str):
                    return {"ok": False, "error": "预览文本必须为字符串"}
                if len(raw_text) > max_preview_len:
                    return {
                        "ok": False,
                        "error": f"预览文本长度不能超过 {max_preview_len} 个字符",
                    }
                from_code = str(data.get("from_code") or "en")
                to_code = str(data.get("to_code") or "zh")
                # 仅执行轻量术语层预览，不强制加载离线/在线翻译模型以防阻塞界面
                result = store.preview(raw_text, from_code, to_code, translator=None)
                return {"ok": True, "result": result}
            return {"ok": False, "error": f"未知术语库操作：{action}"}
        except ValueError as exc:
            return {"ok": False, "error": str(exc)}
        except OSError as exc:
            return {"ok": False, "error": f"保存术语库文件失败：{exc}"}
        except Exception as exc:
            return {"ok": False, "error": f"术语库操作失败：{exc}"}

    @staticmethod
    def _key_from_event(data: dict[str, Any]) -> tuple[int | None, str]:
        code = str(data.get("code") or "")
        key = str(data.get("key") or "")
        if code in KEY_CODES:
            return KEY_CODES[code]
        if code.startswith("Key") and len(code) == 4:
            return ord(code[-1].upper()), code[-1].upper()
        if code.startswith("Digit") and len(code) == 6:
            digit = code[-1]
            return ord(digit), digit
        if code.startswith("F") and code[1:].isdigit():
            number = int(code[1:])
            if 1 <= number <= 24:
                return 0x70 + number - 1, code
        if code == "Escape":
            return None, ""
        if len(key) == 1:
            upper = key.upper()
            return ord(upper), upper
        return None, ""


def run_web_gui(
    auto_close_seconds: float = 0.0, debug: bool = False, *, updater: PortableUpdater | None = None
) -> int:
    if not WEB_INDEX.is_file():
        raise FileNotFoundError(f"未找到界面文件：{WEB_INDEX}")

    controller = DesktopController()
    controller.start()
    overlay_bridge = OverlayBridgeServer(controller, updater)
    overlay_bridge.start()
    overlay_api_url = overlay_bridge.base_url
    main_url = f"{WEB_INDEX.as_uri()}#api={overlay_api_url}"
    window = webview.create_window(
        f"{APP_NAME} · 实时语音翻译",
        url=main_url,
        width=1410,
        height=880,
        min_size=(1040, 720),
        background_color="#f3f3f6",
        text_select=True,
        confirm_close=False,
    )
    setup_lock = threading.Lock()

    def install_vb_cable() -> dict[str, Any]:
        # Keep elevation on the main window's native bridge, outside the HTTP API.
        page_url = str(window.get_current_url() or "")
        if page_url.split("#", 1)[0] != WEB_INDEX.as_uri():
            return {"ok": False, "error": "请在聆译的声音设置中打开安装程序。"}
        if not setup_lock.acquire(blocking=False):
            return {"ok": False, "error": "VB-CABLE 安装程序正在打开或运行。"}
        try:
            devices = controller.command("refresh_devices")
            if not devices["ok"]:
                return devices
            if devices["virtualRouteReady"] or devices["vbCableDetected"]:
                return {"ok": True, "message": "已检测到虚拟音频设备，请直接选择现有设备。"}
            run_vb_cable_setup(VB_CABLE_PACKAGE)
            return {
                "ok": True,
                "message": "安装程序已关闭。如已完成安装，请重启 Windows 后重新检测。",
            }
        except (OSError, RuntimeError) as exc:
            return {"ok": False, "error": str(exc)}
        finally:
            setup_lock.release()

    window.expose(install_vb_cable)
    overlay_rect = controller.get_overlay_state()["rect"]
    overlay_window = webview.create_window(
        "聆译悬浮字幕",
        url=f"{OVERLAY_INDEX.as_uri()}#api={overlay_api_url}",
        x=-10000,
        y=-10000,
        width=overlay_rect["width"],
        height=overlay_rect["height"],
        min_size=(360, 82),
        frameless=True,
        transparent=True,
        on_top=True,
        hidden=True,
        easy_drag=False,
        shadow=False,
        focus=False,
        background_color="#000000",
    )
    settings_window = webview.create_window(
        "聆译悬浮字幕设置",
        url=f"{OVERLAY_SETTINGS_INDEX.as_uri()}#api={overlay_api_url}",
        x=-10000,
        y=-10000,
        width=438,
        height=610,
        min_size=(438, 610),
        frameless=True,
        transparent=True,
        on_top=True,
        hidden=True,
        resizable=False,
        easy_drag=False,
        shadow=False,
        background_color="#000000",
    )
    controller.attach_overlay_windows(overlay_window, settings_window)
    controller.schedule_initial_overlay_hide()

    def on_closed() -> None:
        for auxiliary_window in (overlay_window, settings_window):
            if auxiliary_window in webview.windows:
                auxiliary_window.destroy()

    window.events.closed += on_closed

    def close_after_seconds() -> None:
        time.sleep(max(0.0, auto_close_seconds))
        try:
            window.destroy()
        except Exception:
            pass

    if auto_close_seconds > 0:
        threading.Thread(target=close_after_seconds, daemon=True).start()

    storage_path = PROJECT_ROOT / "config" / "webview"
    storage_path.mkdir(parents=True, exist_ok=True)
    try:
        webview.start(
            func=controller.after_windows_started,
            gui="edgechromium",
            debug=debug,
            icon=str(WINDOW_ICON),
            private_mode=False,
            storage_path=str(storage_path),
        )
    finally:
        controller.shutdown()
        overlay_bridge.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(run_web_gui(debug="--debug" in sys.argv))
