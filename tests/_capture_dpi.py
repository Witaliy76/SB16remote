"""DPI-aware window capture (PrintWindow → BMP).

The capture process must be per-monitor DPI aware: otherwise GetWindowRect
returns virtualized (logical) pixels while the window paints at physical size,
and the bitmap keeps only the top-left corner of the window.
"""
from __future__ import annotations

import ctypes
import os
import struct
from ctypes import wintypes

# --- DPI awareness must be set before any window/DC calls -------------------
try:
    # PER_MONITOR_AWARE_V2
    ctypes.windll.user32.SetProcessDpiAwarenessContext(ctypes.c_void_p(-4))
except Exception:  # pragma: no cover - older Windows
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(2)  # PROCESS_PER_MONITOR_DPI_AWARE
    except Exception:
        ctypes.windll.user32.SetProcessDPIAware()

user32 = ctypes.windll.user32
gdi32 = ctypes.windll.gdi32
PW_RENDERFULLCONTENT = 2


class RECT(ctypes.Structure):
    _fields_ = [
        ("left", ctypes.c_long),
        ("top", ctypes.c_long),
        ("right", ctypes.c_long),
        ("bottom", ctypes.c_long),
    ]


class BITMAPINFOHEADER(ctypes.Structure):
    _fields_ = [
        ("biSize", wintypes.DWORD),
        ("biWidth", ctypes.c_long),
        ("biHeight", ctypes.c_long),
        ("biPlanes", wintypes.WORD),
        ("biBitCount", wintypes.WORD),
        ("biCompression", wintypes.DWORD),
        ("biSizeImage", wintypes.DWORD),
        ("biXPelsPerMeter", ctypes.c_long),
        ("biYPelsPerMeter", ctypes.c_long),
        ("biClrUsed", wintypes.DWORD),
        ("biClrImportant", wintypes.DWORD),
    ]


class BITMAPINFO(ctypes.Structure):
    _fields_ = [("bmiHeader", BITMAPINFOHEADER), ("bmiColors", wintypes.DWORD * 3)]


def find_pult_window(token: str = "Пульт") -> int:
    found: list[int] = []

    @ctypes.WINFUNCTYPE(ctypes.c_bool, wintypes.HWND, wintypes.LPARAM)
    def enum_proc(hwnd, lparam):
        if not user32.IsWindowVisible(hwnd):
            return True
        n = user32.GetWindowTextLengthW(hwnd)
        if n <= 0:
            return True
        buf = ctypes.create_unicode_buffer(n + 1)
        user32.GetWindowTextW(hwnd, buf, n + 1)
        if token in buf.value:
            found.append(hwnd)
        return True

    user32.EnumWindows(enum_proc, 0)
    return found[0] if found else 0


def window_size(hwnd: int) -> tuple[int, int]:
    r = RECT()
    user32.GetWindowRect(hwnd, ctypes.byref(r))
    return (r.right - r.left, r.bottom - r.top)


def dpi_of(hwnd: int) -> int:
    try:
        return int(user32.GetDpiForWindow(hwnd))
    except Exception:
        return 0


def capture(hwnd: int, path: str) -> tuple[int, int]:
    width, height = window_size(hwnd)
    hwnd_dc = user32.GetWindowDC(hwnd)
    mfc_dc = gdi32.CreateCompatibleDC(hwnd_dc)
    bmp = gdi32.CreateCompatibleBitmap(hwnd_dc, width, height)
    gdi32.SelectObject(mfc_dc, bmp)
    ok = user32.PrintWindow(hwnd, mfc_dc, PW_RENDERFULLCONTENT)

    bmi = BITMAPINFO()
    bmi.bmiHeader.biSize = ctypes.sizeof(BITMAPINFOHEADER)
    bmi.bmiHeader.biWidth = width
    bmi.bmiHeader.biHeight = -height  # top-down
    bmi.bmiHeader.biPlanes = 1
    bmi.bmiHeader.biBitCount = 32
    buf = (ctypes.c_ubyte * (width * height * 4))()
    gdi32.GetDIBits(mfc_dc, bmp, 0, height, buf, ctypes.byref(bmi), 0)

    # GetDIBits hands back bottom-up rows for a compatible bitmap, so flip.
    row = (width * 3 + 3) & ~3
    pixels = bytearray(row * height)
    for y in range(height):
        src = (height - 1 - y) * width * 4
        dst = y * row
        for x in range(width):
            i = src + x * 4
            o = dst + x * 3
            pixels[o : o + 3] = bytes((buf[i + 2], buf[i + 1], buf[i]))

    header = struct.pack("<2sIHHI", b"BM", 54 + len(pixels), 0, 0, 54)
    dib = struct.pack(
        "<IIIHHIIIIII", 40, width, height, 1, 24, 0, len(pixels), 0, 0, 0, 0
    )
    with open(path, "wb") as f:
        f.write(header)
        f.write(dib)
        f.write(pixels)

    gdi32.DeleteObject(bmp)
    gdi32.DeleteDC(mfc_dc)
    user32.ReleaseDC(hwnd, hwnd_dc)
    return width, height, bool(ok)


if __name__ == "__main__":
    h = find_pult_window()
    print("hwnd", h, "size", window_size(h) if h else None, "dpi", dpi_of(h) if h else None)
    if h:
        print(capture(h, os.path.join(os.path.dirname(__file__), "dpi_probe.bmp")))
