"""SB16 Pult desktop entry (pywebview + local UI)."""

from __future__ import annotations

import argparse
import os
import sys
import threading
import time
import tkinter as tk
from tkinter import messagebox

ROOT = os.path.dirname(os.path.abspath(__file__))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from bridge import PultBridge  # noqa: E402
from webview2_check import detect_webview2_runtime, missing_runtime_message, WEBVIEW2_DOWNLOAD_URL  # noqa: E402
from window_geom import (  # noqa: E402
    PREFERRED_MIN_SIZE,
    PREFERRED_SIZE,
    fit_window_to_work_area,
    work_area_from_webview_screen,
)


def _show_missing_webview2() -> None:
    root = tk.Tk()
    root.withdraw()
    open_page = messagebox.askyesno(
        "SB16 Пульт — нет WebView2",
        missing_runtime_message() + "\n\nОткрыть страницу загрузки Microsoft?",
        default=messagebox.NO,
    )
    root.destroy()
    if open_page:
        import webbrowser
        webbrowser.open(WEBVIEW2_DOWNLOAD_URL)


def parse_args(argv=None):
    p = argparse.ArgumentParser(description="SB16 Пульт")
    p.add_argument(
        "--demo",
        action="store_true",
        help="In-process fake module (no real serial port)",
    )
    p.add_argument(
        "--volume-on-subscribe",
        action="store_true",
        help="Demo only: emit DSP_VOLUME after accepted DSP_SUBSCRIBE (planned SB change)",
    )
    p.add_argument(
        "--demo-v0",
        action="store_true",
        help="Demo only: emulate the v0 firmware (no CAPS/DESC/STATE at all)",
    )
    p.add_argument(
        "--v1",
        action="store_true",
        help="Run the DFE v1.0 handshake (PING/PROTOCOL_INFO/DEVICE_INFO/SESSION_OPEN) "
             "before reading the parameter model",
    )
    p.add_argument(
        "--demo-admin",
        action="store_true",
        help="Demo only: request Admin at SESSION_OPEN (requires --demo and --v1)",
    )
    p.add_argument(
        "--demo-no-mono",
        action="store_true",
        help="Demo only: emulate firmware 0.1.1, which has no Mono block",
    )
    p.add_argument("--demo-peaks", choices=("all","pre","clip","both","none"), help="Demo peak processors")
    p.add_argument("--demo-new-cards", action="store_true", help="Demo Stereo and Bass Punch")
    p.add_argument("--demo-adaptive-eq", action="store_true",
                   help="Demo only: add synthetic five-band Adaptive EQ")
    args = p.parse_args(argv)
    if args.demo_peaks:
        args.demo_new_cards = True
    if args.demo_new_cards and not args.demo:
        p.error("--demo-new-cards requires --demo")
    if args.demo_adaptive_eq and not args.demo:
        p.error("--demo-adaptive-eq requires --demo")
    if args.demo_admin and (not args.demo or not args.v1):
        p.error("--demo-admin requires both --demo and --v1")
    return args


def _window_geometry():
    """Compute initial window size from the primary screen work area."""
    import webview

    # pywebview 6.2.1: webview.screens → guilib.get_screens()
    # WinForms: Bounds + WorkingArea on Screen.frame (winforms.py get_screens ~1078–1100).
    screens = webview.screens
    if not screens:
        return fit_window_to_work_area(
            preferred_size=PREFERRED_SIZE,
            preferred_min_size=PREFERRED_MIN_SIZE,
            work_size=PREFERRED_SIZE,
            work_origin=(0, 0),
        )
    primary = screens[0]
    work_size, work_origin = work_area_from_webview_screen(primary)
    return fit_window_to_work_area(
        preferred_size=PREFERRED_SIZE,
        preferred_min_size=PREFERRED_MIN_SIZE,
        work_size=work_size,
        work_origin=work_origin,
    )


class WindowClose:
    """Keep WinForms dispatching WebView2 callbacks until bridge replies drain."""

    def __init__(self, window, bridge):
        self.window = window
        self.bridge = bridge
        self.lock = threading.Lock()
        self.closing = threading.Event()
        self.ready = threading.Event()
        self.stopped = False

    def start(self):
        with self.lock:
            if not self.closing.is_set() and not self.stopped:
                self.bridge.start()

    def stop_transport(self):
        with self.lock:
            if not self.stopped:
                self.bridge.close()
                self.stopped = True

    def request(self):
        # FormClosing runs on the UI thread. Waiting here deadlocks Invoke.
        if self.ready.is_set():
            return True
        if not self.closing.is_set():
            self.closing.set()
            threading.Thread(target=self._finish, daemon=True).start()
        return False

    def _finish(self):
        # A renderer that never loads or answers must not prevent exit.
        drained = threading.Event()
        threading.Thread(target=self._drain, args=(drained,), daemon=True).start()
        if not drained.wait(3):
            print("Timed out waiting for WebView2 replies", file=sys.stderr)
        try:
            self.stop_transport()
        finally:
            self.ready.set()
            self.window.destroy()

    def _drain(self, drained):
        self.window.events.loaded.wait(2)
        while not self.ready.is_set():
            if self.window.run_js("window.stopUiPolling?.()") == 0:
                drained.set()
                return
            time.sleep(0.03)


def main(argv=None) -> int:
    args = parse_args(argv)

    ok, _ver = detect_webview2_runtime()
    if not ok:
        _show_missing_webview2()
        print("WebView2 Runtime missing:", WEBVIEW2_DOWNLOAD_URL, file=sys.stderr)
        return 2

    import webview

    ui = os.path.join(ROOT, "ui", "index.html")
    bridge = PultBridge(
        demo=args.demo,
        volume_on_subscribe=args.volume_on_subscribe,
        demo_model_version=0 if args.demo_v0 else 1,
        v1_handshake=args.v1,
        demo_admin=args.demo_admin,
        demo_mono=not args.demo_no_mono,
        demo_adaptive_eq=args.demo_adaptive_eq, demo_new_cards=args.demo_new_cards,
        demo_peaks=args.demo_peaks,
    )
    geom = _window_geometry()

    window = webview.create_window(
        "SB16remote" + (" — DEMO" if args.demo else ""),
        url=ui,
        js_api=bridge,
        width=int(geom["width"]),
        height=int(geom["height"]),
        min_size=tuple(geom["min_size"]),  # type: ignore[arg-type]
        x=int(geom["x"]),
        y=int(geom["y"]),
        background_color="#121417",
    )

    from preset_file_bridge import _dialog
    bridge._pick_open = lambda: _dialog(window)
    bridge._pick_save = lambda name: _dialog(window, True, name)
    window.events.minimized += lambda: setattr(bridge, "_window_minimized", True)
    window.events.restored += lambda: setattr(bridge, "_window_minimized", False)
    window.events.maximized += lambda: setattr(bridge, "_window_minimized", False)

    close = WindowClose(window, bridge)
    window.events.closing += close.request
    try:
        webview.start(close.start, gui="edgechromium")
    finally:
        close.stop_transport()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
