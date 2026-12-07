"""Detect Evergreen WebView2 Runtime via Microsoft's documented registry keys.

Source: https://learn.microsoft.com/en-us/microsoft-edge/webview2/concepts/distribution
(section "Detect if a WebView2 Runtime is already installed").
"""

from __future__ import annotations

import sys
from typing import Optional, Tuple

WEBVIEW2_DOWNLOAD_URL = "https://developer.microsoft.com/microsoft-edge/webview2/"

# GUID for Evergreen WebView2 Runtime client
_WV2_CLIENT = "{F3017226-FE2A-4295-8BDF-00C3A9A7E4C5}"


def _read_pv(root, path: str) -> Optional[str]:
    try:
        import winreg
    except ImportError:
        return None
    try:
        with winreg.OpenKey(root, path) as key:
            value, _ = winreg.QueryValueEx(key, "pv")
            if isinstance(value, str) and value and value != "0.0.0.0":
                return value
    except OSError:
        return None
    return None


def detect_webview2_runtime() -> Tuple[bool, Optional[str]]:
    """Return (installed, version_or_None) per Microsoft Learn registry check."""
    if sys.platform != "win32":
        return False, None
    import winreg

    # 64-bit Windows locations (also try non-WOW path for completeness).
    candidates = [
        (winreg.HKEY_LOCAL_MACHINE,
         rf"SOFTWARE\WOW6432Node\Microsoft\EdgeUpdate\Clients\{_WV2_CLIENT}"),
        (winreg.HKEY_LOCAL_MACHINE,
         rf"SOFTWARE\Microsoft\EdgeUpdate\Clients\{_WV2_CLIENT}"),
        (winreg.HKEY_CURRENT_USER,
         rf"Software\Microsoft\EdgeUpdate\Clients\{_WV2_CLIENT}"),
    ]
    for root, path in candidates:
        pv = _read_pv(root, path)
        if pv:
            return True, pv
    return False, None


def missing_runtime_message() -> str:
    return (
        "Не найден Microsoft Edge WebView2 Runtime.\n\n"
        "Установите Evergreen Runtime и запустите пульт снова:\n"
        f"{WEBVIEW2_DOWNLOAD_URL}"
    )
