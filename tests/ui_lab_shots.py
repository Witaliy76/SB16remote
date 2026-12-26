"""Demo screenshots for UI Lab acceptance: dashboard, mono editor, journal (no COM).

Usage: ui_lab_shots.py <out dir> [--no-mono]
"""
from __future__ import annotations

import pathlib
import struct
import sys
import time
import zlib

import journal_shots as js_shots

import webview

LAYOUT = """JSON.stringify([...document.querySelectorAll('#strips>section')].map(e=>{
 const r=e.getBoundingClientRect();
 return [e.dataset.strip,Math.round(r.x),Math.round(r.y),Math.round(r.width),Math.round(r.height),
         e.scrollHeight>e.clientHeight+1?'SCROLL':'']}))"""


def bmp_to_png(bmp: pathlib.Path, png: pathlib.Path) -> None:
    """capture() writes R,G,B into a BMP that must hold B,G,R; PNG wants R,G,B."""
    raw = bmp.read_bytes()
    width, height = struct.unpack_from("<ii", raw, 18)
    stride = (width * 3 + 3) & ~3
    rows = b"".join(
        b"\0" + raw[54 + y * stride : 54 + y * stride + width * 3]
        for y in range(height - 1, -1, -1)
    )

    def chunk(tag: bytes, data: bytes) -> bytes:
        return (struct.pack(">I", len(data)) + tag + data
                + struct.pack(">I", zlib.crc32(tag + data)))

    png.write_bytes(
        b"\x89PNG\r\n\x1a\n"
        + chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0))
        + chunk(b"IDAT", zlib.compress(rows, 9))
        + chunk(b"IEND", b"")
    )


def shot(win, name: str) -> None:
    time.sleep(0.55)
    bmp = js_shots.out / f"{name}.bmp"
    js_shots.capture(win.native.Handle.ToInt64(), str(bmp))
    bmp_to_png(bmp, bmp.with_suffix(".png"))
    bmp.unlink()


def check():
    w = webview.windows[0]
    js = w.evaluate_js
    try:
        for _ in range(100):
            if js("!!document.querySelector('.sg-open')"):
                break
            time.sleep(0.1)
        time.sleep(1.0)
        if js("window.__pultLog.isOpen()"):
            js("document.getElementById('logToggle').click()")
        for width, height in ((1424, 900), (1058, 680)):
            w.resize(width, height)
            time.sleep(0.6)
            shot(w, f"dashboard-{width}")
            print(width, js(LAYOUT))
        w.resize(1424, 900)
        if js("!!document.querySelector('[data-strip=mono] .sg-open')"):
            js("document.querySelector('[data-strip=mono] .sg-open').click()")
            time.sleep(0.5)
            shot(w, "mono-editor-1424")
            js("document.querySelector('[data-strip=mono] .sg-open').click()")
        else:
            print("mono card has no editor button")
        js("document.getElementById('logToggle').click()")
        js_shots.bridge.set_block("multiband", 0)
        time.sleep(2.0)
        shot(w, "journal-1424")
    except Exception:
        import traceback

        js_shots.errors.append(traceback.format_exc())
    finally:
        w.destroy()


if __name__ == "__main__":
    js_shots.check = check
    js_shots.app.PultBridge = js_shots.demo
    webview.start = js_shots.run
    argv = ["--demo", "--v1", "--volume-on-subscribe"]
    if "--no-mono" in sys.argv:
        argv.append("--demo-no-mono")
    js_shots.app.main(argv)
    if js_shots.errors:
        raise AssertionError(js_shots.errors)
