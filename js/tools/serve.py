"""Show the page in a browser with the demo module. For a PC only, not for the radio.

Run: ``python3 js/tools/serve.py [port]`` (needs ``pip install websockets``), open the printed address.
``/`` is ui/index.html plus js/web/main.js, ``/one`` is the single file made by make_page.mjs,
``/dfews`` is the byte pipe to the module.
"""
import asyncio
import mimetypes
import sys
from http import HTTPStatus
from pathlib import Path

from websockets.asyncio.server import serve
from websockets.datastructures import Headers
from websockets.http11 import Response

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from demo_module import DemoSerial, FakeModule  # noqa: E402

STYLE = '<link rel="stylesheet" href="js/web/phone.css">\n</head>'
SCRIPT = '<script type="module" src="js/web/main.js"></script>\n</body>'


def answer(status, body=b"", kind="text/plain", extra=()):
    headers = Headers([("Content-Type", kind), ("Content-Length", str(len(body))), ("Cache-Control", "no-store"), *extra])
    return Response(status.value, status.phrase, headers, body)


def page(_connection, request):
    path = request.path.split("?")[0]
    if path == "/dfews":
        return None
    if path == "/":
        html = (ROOT / "ui/index.html").read_text(encoding="utf-8")
        html = html.replace("</head>", STYLE).replace("</body>", SCRIPT)
        return answer(HTTPStatus.OK, html.encode(), "text/html; charset=utf-8")
    if path == "/one":
        file = ROOT / "js/dist/dfe.html.gz"
        if not file.is_file():
            return answer(HTTPStatus.NOT_FOUND, b"run: node js/tools/make_page.mjs")
        return answer(HTTPStatus.OK, file.read_bytes(), "text/html; charset=utf-8", [("Content-Encoding", "gzip")])
    base = ROOT if path.startswith("/js/") else ROOT / "ui"
    file = (base / path.lstrip("/")).resolve()
    allowed = ROOT / "js" if base == ROOT else base
    if not file.is_relative_to(allowed) or not file.is_file():
        return answer(HTTPStatus.NOT_FOUND)
    kind = "text/javascript" if file.suffix == ".js" else mimetypes.guess_type(file.name)[0] or "application/octet-stream"
    return answer(HTTPStatus.OK, file.read_bytes(), kind)


async def pipe(socket):
    # Every page gets its own module; a real radio has one and lets one page in.
    serial = DemoSerial(FakeModule(model_version=1, v1_handshake=True, mono=True))
    serial.open()

    async def to_page():
        while True:
            serial._module.tick()
            if data := serial._module.pop_to_host(1024):
                await socket.send(data)
            await asyncio.sleep(0.02)

    task = asyncio.create_task(to_page())
    try:
        async for data in socket:
            if isinstance(data, bytes):
                serial.write(data)
    finally:
        task.cancel()
        serial.close()


async def main():
    port = int(sys.argv[1]) if len(sys.argv) > 1 else 8765
    async with serve(pipe, "127.0.0.1", port, process_request=page):
        print(f"http://127.0.0.1:{port}/", flush=True)
        await asyncio.Future()


if __name__ == "__main__":
    asyncio.run(main())
