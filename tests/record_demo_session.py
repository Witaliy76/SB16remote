"""Record the Python pult talking to the demo module: the sample for the JavaScript port.

Run: ``python3 tests/record_demo_session.py`` rewrites ``js/fixtures/demo_session.json``.
``wire``: [milliseconds, "pult" | "module", hex bytes]. ``calls``: what the page asked
and what the bridge answered. Times and signal levels differ from run to run.
"""
import json
import subprocess
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import bridge  # noqa: E402

wire, calls = [], []
started = time.monotonic()


def now():
    return round((time.monotonic() - started) * 1000)


def note(side, data):
    if data:
        # Serial reads are tiny; join the ones of the same side within 10 ms.
        if wire and wire[-1][1] == side and now() - wire[-1][0] < 10:
            wire[-1][2] += data.hex()
        else:
            wire.append([now(), side, data.hex()])


make_hooks = bridge.make_demo_transport_hooks


def recording_hooks(*args, **kwargs):
    module, factory, find_port, opened = make_hooks(*args, **kwargs)

    def recording_factory(port="DEMO"):
        serial = factory(port)
        read, write = serial.read, serial.write

        def spy_read(size=1):
            data = read(size)
            note("module", data)
            return data

        def spy_write(data):
            note("pult", bytes(data))
            return write(data)

        serial.read, serial.write = spy_read, spy_write
        return serial

    return module, recording_factory, find_port, opened


def main():
    bridge.make_demo_transport_hooks = recording_hooks
    with tempfile.TemporaryDirectory() as folder:
        pult = bridge.PultBridge(demo=True, v1_handshake=True, demo_admin=True, settings_path=Path(folder) / "s.json")

        def call(name, *args, wait=0.4):
            at = now()
            answer = getattr(pult, name)(*args)
            calls.append({"ms": at, "name": name, "args": args, "answer": answer})
            time.sleep(wait)
            return answer

        pult.start()
        time.sleep(3)
        call("get_state")
        call("get_model")
        call("get_meters")
        call("apply_volume", -1000, 0, 0)
        call("nudge_volume", -1.0)
        call("toggle_mute")
        call("toggle_mute")
        call("set_bypass", 1, wait=0.8)
        call("set_bypass", 0, wait=0.8)
        call("set_block", "tone", False)
        call("set_block", "tone", True)
        call("set_param", "tone.ls_gain", 2.5)
        call("set_param", "tone.ls_gain", 0.0)
        call("set_param", "tone.ls_gain", 1e9)
        call("get_device_presets")
        call("refresh_device_presets", wait=0.8)
        call("demo_action", "format", {"rate_hz": 44100, "slot_bits": 16}, wait=0.8)
        call("demo_action", "log", "demo log")
        call("demo_action", "reboot", wait=3)
        call("get_state")
        call("get_model")
        pult.close()

    api = sorted(n for n in dir(bridge.PultBridge) if not n.startswith("_") and callable(getattr(bridge.PultBridge, n)))
    commit = subprocess.run(["git", "log", "-1", "--format=%H", "--", "bridge.py", "proto_v1.py", "codec.py", "demo_module.py"],
                            cwd=ROOT, capture_output=True, text=True, check=True).stdout.strip()
    rows = {"pult_commit": commit, "bridge_functions": api, "calls": calls, "wire": wire}
    body = ",\n".join(
        f'"{key}": [\n' + ",\n".join(json.dumps(x, ensure_ascii=False, default=str) for x in value) + "\n]"
        if key in ("calls", "wire") else f'"{key}": {json.dumps(value)}'
        for key, value in rows.items()
    )
    target = ROOT / "js/fixtures/demo_session.json"
    target.write_text("{\n" + body + "\n}\n", encoding="utf-8")
    sizes = {side: sum(len(x[2]) // 2 for x in wire if x[1] == side) for side in ("pult", "module")}
    print(f"{target.relative_to(ROOT)}: {len(calls)} calls, bytes {sizes}, {now() / 1000:.1f} s, api {len(api)}")
    for c in calls:
        print(c["name"], c["args"], str(c["answer"])[:110])


if __name__ == "__main__":
    main()
