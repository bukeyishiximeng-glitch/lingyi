"""Extract Windows executable icons as PNG bytes without extra dependencies."""

from __future__ import annotations

import ctypes
import struct
import zlib
from ctypes import wintypes
from pathlib import Path


class _IconInfo(ctypes.Structure):
    _fields_ = [
        ("fIcon", wintypes.BOOL),
        ("xHotspot", wintypes.DWORD),
        ("yHotspot", wintypes.DWORD),
        ("hbmMask", wintypes.HANDLE),
        ("hbmColor", wintypes.HANDLE),
    ]


class _BitmapInfoHeader(ctypes.Structure):
    _fields_ = [
        ("biSize", wintypes.DWORD),
        ("biWidth", wintypes.LONG),
        ("biHeight", wintypes.LONG),
        ("biPlanes", wintypes.WORD),
        ("biBitCount", wintypes.WORD),
        ("biCompression", wintypes.DWORD),
        ("biSizeImage", wintypes.DWORD),
        ("biXPelsPerMeter", wintypes.LONG),
        ("biYPelsPerMeter", wintypes.LONG),
        ("biClrUsed", wintypes.DWORD),
        ("biClrImportant", wintypes.DWORD),
    ]


def _png_chunk(kind: bytes, data: bytes) -> bytes:
    return (
        struct.pack(">I", len(data))
        + kind
        + data
        + struct.pack(">I", zlib.crc32(kind + data) & 0xFFFFFFFF)
    )


def _rgba_to_png(rgba: bytes, width: int, height: int) -> bytes:
    rows = []
    stride = width * 4
    for y in range(height):
        rows.append(b"\x00" + rgba[y * stride : (y + 1) * stride])
    raw = b"".join(rows)
    header = struct.pack(
        ">IIBBBBB",
        width,
        height,
        8,
        6,
        0,
        0,
        0,
    )
    return (
        b"\x89PNG\r\n\x1a\n"
        + _png_chunk(b"IHDR", header)
        + _png_chunk(b"IDAT", zlib.compress(raw, 9))
        + _png_chunk(b"IEND", b"")
    )


def extract_icon_png(exe_path: str | Path, size: int = 32) -> bytes | None:
    """Return a PNG-encoded 32-bit RGBA application icon, or None."""

    if not exe_path or not Path(exe_path).is_file():
        return None
    try:
        user32 = ctypes.windll.user32
        shell32 = ctypes.windll.shell32
        gdi32 = ctypes.windll.gdi32
        shell32.ExtractIconExW.argtypes = [
            wintypes.LPCWSTR,
            ctypes.c_int,
            ctypes.POINTER(wintypes.HANDLE),
            ctypes.POINTER(wintypes.HANDLE),
            wintypes.UINT,
        ]
        shell32.ExtractIconExW.restype = wintypes.UINT
        user32.GetIconInfo.argtypes = [
            wintypes.HANDLE,
            ctypes.POINTER(_IconInfo),
        ]
        user32.GetIconInfo.restype = wintypes.BOOL
        user32.DestroyIcon.argtypes = [wintypes.HANDLE]
        user32.GetDC.argtypes = [wintypes.HANDLE]
        user32.GetDC.restype = wintypes.HANDLE
        gdi32.GetDIBits.argtypes = [
            wintypes.HANDLE,
            wintypes.HANDLE,
            wintypes.UINT,
            wintypes.UINT,
            ctypes.c_void_p,
            ctypes.c_void_p,
            wintypes.UINT,
        ]
        gdi32.GetDIBits.restype = ctypes.c_int
        gdi32.DeleteObject.argtypes = [wintypes.HANDLE]
        user32.ReleaseDC.argtypes = [wintypes.HANDLE, wintypes.HANDLE]

        large = wintypes.HANDLE()
        count = shell32.ExtractIconExW(
            str(exe_path),
            0,
            ctypes.byref(large),
            None,
            1,
        )
        if count == 0 or not large.value:
            return None
        icon = large
        info = _IconInfo()
        if not user32.GetIconInfo(icon, ctypes.byref(info)):
            user32.DestroyIcon(icon)
            return None
        if not info.hbmColor:
            if info.hbmMask:
                gdi32.DeleteObject(info.hbmMask)
            user32.DestroyIcon(icon)
            return None

        header = _BitmapInfoHeader()
        header.biSize = ctypes.sizeof(_BitmapInfoHeader)
        header.biWidth = size
        header.biHeight = -size
        header.biPlanes = 1
        header.biBitCount = 32
        header.biCompression = 0
        pixels = ctypes.create_string_buffer(size * size * 4)
        hdc = user32.GetDC(None)
        lines = gdi32.GetDIBits(
            hdc,
            info.hbmColor,
            0,
            size,
            pixels,
            ctypes.byref(header),
            0,
        )
        user32.ReleaseDC(None, hdc)
        gdi32.DeleteObject(info.hbmColor)
        if info.hbmMask:
            gdi32.DeleteObject(info.hbmMask)
        user32.DestroyIcon(icon)
        if lines == 0:
            return None

        raw = pixels.raw
        has_alpha = any(raw[index] for index in range(3, len(raw), 4))
        rgba = bytearray(len(raw))
        for index in range(0, len(raw), 4):
            blue, green, red, alpha = raw[index : index + 4]
            if not has_alpha:
                alpha = 255 if (red or green or blue) else 0
            rgba[index : index + 4] = bytes((red, green, blue, alpha))
        return _rgba_to_png(bytes(rgba), size, size)
    except Exception:
        return None
