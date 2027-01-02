"""Compare js/pult.js with the Python pult: same demo module, same answers for the page.

Run: ``python3 tests/js_view_parity.py`` (needs Node.js 20). Also breaks the link in several ways.
"""
import json
import queue
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import bridge  # noqa: E402
import codec  # noqa: E402
import proto_v1  # noqa: E402
from demo_module import DemoSerial, FakeModule  # noqa: E402

WRITES = {codec.MSG_DSP_SET_PARAM, proto_v1.MSG_SET_BLOCK, *range(0x45, 0x48), 0x4D, 0x56, 0x57}


class JsPult:
    """js/tools/view.mjs on one side, a FakeModule on the other."""

    def __init__(self, module):
        self.module = module
        self.serial = DemoSerial(module)
        self.serial.open()
        self.node = subprocess.Popen(
            ["node", ROOT / "js/tools/view.mjs"], stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True, encoding="utf-8")
        self.answers = queue.Queue()
        self.decoder = codec.SlipDecoder()
        self.sent = []
        self.lose = 0  # how many requests to drop on the way
        self.mute = False
        self.stop = False
        self.lock = threading.Lock()
        threading.Thread(target=self._from_node, daemon=True).start()
        threading.Thread(target=self._to_node, daemon=True).start()

    def _say(self, message):
        with self.lock:
            self.node.stdin.write(json.dumps(message) + "\n")
            self.node.stdin.flush()

    def _from_node(self):
        for line in self.node.stdout:
            message = json.loads(line)
            if "tx" not in message:
                self.answers.put(message["answer"])
                continue
            data = bytes.fromhex(message["tx"])
            self.sent += [f for f in map(self.decoder.feed, data) if f]
            if self.lose:
                self.lose -= 1
            else:
                self.serial.write(data)

    def _to_node(self):
        while not self.stop:
            data = self.serial.read(512)
            if data and not self.mute:
                self._say({"rx": data.hex()})

    def call(self, name, *args):
        self._say({"call": name, "args": args})
        return self.answers.get(timeout=5)

    def wait(self, check, seconds=12):
        end = time.monotonic() + seconds
        while time.monotonic() < end:
            state = self.call("get_state")
            if check(state):
                return state
            time.sleep(0.05)
        raise AssertionError(f"timeout, link {state['link_status']}, logs {self.call('get_logs')['lines'][-5:]}")

    def close(self):
        self.stop = True
        self.node.kill()


def new_module(**kwargs):
    return FakeModule(model_version=1, v1_handshake=True, mono=True, **kwargs)


def ready(state):
    return state["model"] and state["eq_curve"] and state["load"] and state["meters"]


def view_only(model):
    """What a Python pult would say if it had no right to write."""
    model = json.loads(json.dumps(model))
    model["read_only"] = True
    model.pop("epoch")
    for column in model["columns"]:
        column["read_only"] = True
        if "block" in column:
            column["block"]["can_disable"] = False
        for param in column["params"]:
            param["read_only"] = True
    return model


def shape(value):
    """Keys and types, numbers of both kinds alike."""
    if isinstance(value, dict):
        return {k: shape(v) for k, v in value.items()}
    if isinstance(value, bool) or value is None:
        return str(type(value))
    return "number" if isinstance(value, (int, float)) else type(value).__name__


def compare(**kinds):
    flags = {f"demo_{k}": v for k, v in kinds.items()}
    with tempfile.TemporaryDirectory() as folder:
        python = bridge.PultBridge(demo=True, v1_handshake=True, settings_path=Path(folder) / "s.json", demo_mono=True, **flags)
        python.start()
        js = JsPult(new_module(**kinds))
        mine = js.wait(ready)
        time.sleep(2)
        theirs = python.get_state()
        a, b = view_only(js.call("get_model", -1)), view_only(python.get_model())
        for key in b:
            assert a[key] == b[key], f"model.{key} differs"
        params = theirs["param_live"]["by_id"]
        for name, live in mine["param_live"]["by_id"].items():
            assert (live["value"], live["text"]) == (params[name]["value"], params[name]["text"]), name
        for name, live in mine["block_live"]["by_name"].items():
            assert {**live, "can_disable": None} == {**theirs["block_live"]["by_name"][name], "can_disable": None}, name
        for key in ("firmware", "volume", "meter_list", "link_status", "load_status", "eq_curve_status"):
            assert mine[key] == theirs[key], (key, mine[key], theirs[key])
        for key in ("link", "load", "meters", "bypass", "volume_ui", "stats"):
            assert shape(mine[key]) == shape(theirs[key]), key
        assert mine["eq_curve"]["points"] == theirs["eq_curve"]["points"]
        meters = python.get_meters()
        assert shape(js.call("get_meters")) == shape(meters)
        python.stop()
        js.close()
        return len(params), len(json.dumps(b["columns"]))


def faults():
    module = new_module()
    module.busy_caps_left = 3
    module.drop_caps = 1
    js = JsPult(module)
    js.lose = 2
    js.wait(ready)
    yield "занят, потерянные запросы"

    target = next(p for c in js.call("get_model", -1)["columns"] for p in c["params"] if p["type_name"] == "FLOAT")
    value = (target["min"] + target["max"]) / 2
    module.emit_external_param(target["index"], value)
    js.wait(lambda s: abs(s["param_live"]["by_id"][target["id"]]["value"] - value) < 1e-3)
    fresh = [p for c in js.call("get_model", -1)["columns"] for p in c["params"] if p["id"] == target["id"]]
    assert abs(fresh[0]["value"] - value) < 1e-3
    slot = js.call("get_state")["block_live"]["by_name"]["tone"]["slot"]
    module.emit_block_event(slot, enabled=False)
    js.wait(lambda s: not s["block_live"]["by_name"]["tone"]["enabled"])
    yield "изменение параметра и блока на модуле"

    epoch = js.call("get_state")["model"]["epoch"]
    assert js.call("get_model", epoch) == {"epoch": epoch, "changed": False}
    module.emit_state_resync()
    js.wait(lambda s: ready(s) and s["model"]["epoch"] > epoch)
    yield "STATE_RESYNC"

    epoch = js.call("get_state")["model"]["epoch"]
    module.reboot()
    js.wait(lambda s: ready(s) and s["model"]["epoch"] > epoch)
    yield "перезагрузка модуля"

    js.mute = True
    js.wait(lambda s: s["link_status"] == "no_reply" and s["meters"] is None)
    js.mute = False
    js.wait(lambda s: s["link_status"] == "online" and ready(s))
    yield "тишина и возврат связи"

    before = len(js.sent)
    for name, args in (("set_param", ["tone.ls_gain", 3]), ("set_block", ["tone", 0]), ("set_bypass", [1]),
                       ("apply_volume", [-1000, 0, 0]), ("toggle_mute", []), ("store_preset", ["delete", "x"])):
        assert js.call(name, *args)["ok"] is False, name
    time.sleep(0.3)
    assert not [f for f in js.sent if f.type in WRITES]
    # VOLUME and BYPASS without a payload only read.
    assert not [f for f in js.sent if f.type in (codec.MSG_DSP_SET_VOLUME, proto_v1.MSG_BYPASS) and f.payload]
    assert module._granted_role == proto_v1.ROLE_OBSERVER and len(js.sent) >= before
    yield "команды записи не уходят"
    js.close()


if __name__ == "__main__":
    for kinds in ({}, {"adaptive_eq": True}, {"adaptive_eq": True, "new_cards": True}, {"peaks": "all"}):
        count, size = compare(**kinds)
        print(f"сверка {kinds or 'обычная'}: параметров {count}, колонки {size} знаков, расхождений нет")
    for name in faults():
        print(f"сбой «{name}»: пройдено")
