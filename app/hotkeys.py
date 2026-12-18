"""Keyboard helpers for configurable push-to-talk keys."""

from __future__ import annotations

from typing import Any


PTT_KEY_NAMES: dict[int, str] = {
    0x08: "退格",
    0x09: "Tab",
    0x0D: "回车",
    0x1B: "Esc",
    0x14: "Caps Lock",
    0x20: "空格",
    0x21: "Page Up",
    0x22: "Page Down",
    0x23: "End",
    0x24: "Home",
    0x25: "左方向键",
    0x26: "上方向键",
    0x27: "右方向键",
    0x28: "下方向键",
    0x2D: "Insert",
    0x2E: "Delete",
    0xA0: "左 Shift",
    0xA1: "右 Shift",
    0xA2: "左 Ctrl",
    0xA3: "右 Ctrl",
    0xA4: "左 Alt",
    0xA5: "右 Alt",
}
PTT_KEY_NAMES.update({0x30 + index: str(index) for index in range(10)})
PTT_KEY_NAMES.update({0x41 + index: chr(ord("A") + index) for index in range(26)})
PTT_KEY_NAMES.update({0x60 + index: f"小键盘 {index}" for index in range(10)})
PTT_KEY_NAMES.update({0x70 + index: f"F{index + 1}" for index in range(24)})

MODIFIER_VKS = {0xA0, 0xA1, 0xA2, 0xA3, 0xA4, 0xA5}


def key_display_name(vk: int) -> str:
    return PTT_KEY_NAMES.get(vk, f"按键 {vk}")


def detect_pressed_key(user32: Any) -> int | None:
    """Return the first currently pressed supported key, preferring non-modifiers."""

    ordered = [
        vk for vk in PTT_KEY_NAMES if vk not in MODIFIER_VKS
    ] + [vk for vk in MODIFIER_VKS if vk in PTT_KEY_NAMES]
    for vk in ordered:
        if int(user32.GetAsyncKeyState(vk)) & 0x8000:
            return vk
    return None


def is_key_down(user32: Any, vk: int | None) -> bool:
    if vk is None:
        return False
    return bool(int(user32.GetAsyncKeyState(vk)) & 0x8000)
