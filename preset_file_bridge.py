"""Preset file operations. Only tokens and display data cross the webview boundary."""
import json
import os
from pathlib import Path
import re
import secrets
import tempfile
import threading
import time

import preset_file as pf
import presets
import proto_v1


def _name(dp, pid):
    return next((e["name"] for e in dp["items"] if e["id"] == pid), None)


def _identity(dp):
    return {s["id"]: (s["populated"], _name(dp, s["id"]), s.get("state"))
            for s in dp.get("meta", {}).get("slots", [])}


def _dialog(window, save=False, name=""):
    import webview
    kind = webview.FileDialog.SAVE if save else webview.FileDialog.OPEN
    result = window.create_file_dialog(kind, save_filename=name,
                                       file_types=("SB16 preset (*.json)",))
    if isinstance(result, (tuple, list)):
        result = result[0] if result else None
    return Path(result) if result else None


def _fail(code):
    return {"ok": False, "error": code}


def _write(path, data):
    if path.suffix.lower() != ".json":
        path = path.with_name(path.name + ".json")
        if path.exists():
            raise FileExistsError("Choose the exact JSON name to replace an existing file")
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as tmp:
        temp = Path(tmp.name)
    try:
        temp.write_text(json.dumps(data, ensure_ascii=False, indent=2, allow_nan=False)
                        + "\n", encoding="utf-8")
        os.replace(temp, path)
    finally:
        temp.unlink(missing_ok=True)


class PresetFiles:
    def _init_files(self):
        self._file_condition = threading.Condition(self._lock)
        self._file_tokens = {}
        self._pick_open = lambda: None
        self._pick_save = lambda name: None
        self._file_event = None

    def _check_file(self, p, dp):
        blocks = {r["name"] for r in (self._blocks_catalog or {}).get("records", [])
                  if r.get("present", True)}
        return pf.check(p, self._model, blocks or None, dp.get("max_size") or 8192)

    def _prepare_files(self, paths, context):
        files = [pf.read(path) for path in paths]
        with self._lock:
            dp = self._state["device_presets"]
            if (dp["status"] not in ("idle", "error") or not self._device_presets_gate_unlocked()[0] or self._model is None
                    or context != self._file_context(dp)):
                return _fail("changed")
            items = []
            self._file_tokens.clear()
            for p in files:
                clean, unknown, warnings = self._check_file(p, dp)
                token = secrets.token_hex(16)
                self._file_tokens[token] = (context, p)
                items.append(dict(token=token, name=p["name"], blocks=clean["blocks"],
                                  unknown=unknown, warnings=warnings))
            result = {"ok": True, "items": items}
            if len(items) == 1:
                result.update(items[0])
            return result

    def _file_context(self, dp):
        return (id(dp), id(self._model), _identity(dp))

    def _pick(self, bundled):
        with self._lock:
            context = self._file_context(self._state["device_presets"])
        try:
            if bundled:
                paths = [pf.ROOT / (stem + ".json") for stem in pf.SET]
            else:
                path = self._pick_open()
                if not path:
                    return {"cancelled": True}
                paths = [path]
            return self._prepare_files(paths, context)
        except (OSError, UnicodeError, json.JSONDecodeError, RecursionError):
            return _fail("file")
        except ValueError as exc:
            return _fail(str(exc)[:100])

    def pick_preset_file(self):
        return self._pick(False)

    def list_bundled_presets(self):
        result = self._pick(True)
        if result.get("ok"):
            result["separate"] = [
                {"name": "Витрина", "file": "default.json"},
                {"name": "Мягкий фон", "file": "gentle.json"},
            ]
        return result

    def _file_message(self, dp, msg):
        # Called with the bridge lock held. Never wait on the serial thread.
        kind = msg["kind"]
        if kind == "upload_progress":
            dp["upload"] = dict(dp["upload"], wire=msg["phase"])
        elif kind in ("preview", "list", "error", "upload_done", "upload_error"):
            if kind == "list":
                dp.update(items=msg["items"], meta=msg["meta"], max_size=msg["max_size"],
                          max_presets=msg["max_presets"], read_at=self._clock())
            self._file_event = msg
            self._file_condition.notify_all()
        else:
            return False
        return True

    def _exchange(self, dp, operation, *args):
        self._file_event = None
        if not operation(*args):
            raise RuntimeError("busy")
        deadline = time.monotonic() + 55
        while self._file_event is None:
            if (self._state["device_presets"] is not dp or not self._transport
                    or not self._state.get("port_open")):
                raise RuntimeError("disconnected")
            if time.monotonic() >= deadline:
                raise RuntimeError("timeout")
            self._file_condition.wait(.15)
        if self._state["device_presets"] is not dp:
            raise RuntimeError("disconnected")
        return self._file_event

    def _list_for_file(self, dp):
        if self._exchange(dp, self._transport.request_device_preset_list)["kind"] != "list":
            raise RuntimeError("list")

    def _read_for_file(self, dp, pid):
        msg = self._exchange(dp, self._transport.request_device_preset_read, bytes.fromhex(pid))
        if msg["kind"] != "preview" or msg["id"] != pid:
            raise RuntimeError("read")
        return msg["summary"]

    def _ready_file(self, dp, write):
        if not self._transport or not self._device_presets_gate_unlocked()[0]:
            raise RuntimeError("disconnected")
        if write and not self._device_preset_apply_allowed_unlocked(self._state)[0]:
            raise RuntimeError("permission")
        if dp.get("meta", {}).get("pending_flags", 0) & 1:
            raise RuntimeError("busy")

    def upload_presets(self, items, skip_unknown=False):
        with self._lock:
            dp = self._state["device_presets"]
            if dp["status"] not in ("idle", "error"):
                return _fail("busy")
            if not isinstance(items, list) or len(items) not in (1, 3):
                return _fail("items")
            try:
                self._ready_file(dp, True)
                context = self._file_context(dp)
                expected = context[2].copy()
                todo = []
                for item in items:
                    pid = item["slot_id"]
                    origin, p = self._file_tokens[item["token"]]
                    if (origin != context or pid not in expected or expected[pid][2] == "unknown"
                            or item.get("previous", expected[pid][1] or "") != (expected[pid][1] or "")):
                        return _fail("changed")
                    clean, unknown, _ = self._check_file(p, dp)
                    if unknown and skip_unknown is not True:
                        return _fail("unknown")
                    todo.append((pid, p["name"], pf.to_content(clean)))
                if len(todo) == 3 and [r[0] for r in todo] != list(expected):
                    return _fail("items")
            except (TypeError, KeyError, ValueError, RuntimeError) as exc:
                return _fail(str(exc)[:80])
            self._file_tokens.clear()
            dp.update(status="upload", error=None)
            done = []
            uncertain = False
            try:
                for i, (pid, name, body) in enumerate(todo):
                    progress = dict(step=i+1, total=len(todo), slot_id=pid, name=name,
                                    done=list(done), phase="checking", error=None)
                    dp["upload"] = progress
                    if i:
                        until = time.monotonic()+1
                        while time.monotonic() < until:
                            self._file_condition.wait(max(0, until-time.monotonic()))
                    if self._state["device_presets"] is not dp or id(self._model) != context[1]:
                        raise RuntimeError("changed")
                    self._ready_file(dp, True)
                    self._list_for_file(dp)
                    self._ready_file(dp, True)
                    if (_identity(dp).get(pid) != expected[pid] or id(self._model) != context[1]
                            or len(body) > dp["max_size"]):
                        raise RuntimeError("changed")
                    dp["upload"] = dict(progress, phase="writing")
                    uncertain = True
                    answer = self._exchange(dp, self._transport.request_preset_upload,
                                            bytes.fromhex(pid), name, body)
                    if answer["kind"] == "upload_done" and answer["id"] != pid:
                        raise RuntimeError("mismatch")
                    if answer["kind"] != "upload_done":
                        detail = answer.get("detail", "")
                        if not detail.startswith("commit unanswered"):
                            uncertain = detail == "disconnected"
                            if detail.startswith(("begin unanswered", "chunk unanswered")):
                                raise RuntimeError("no_response")
                            raise RuntimeError("busy" if "Mute" in detail or "BUSY" in detail
                                               else "disconnected" if uncertain else "rejected")
                        phase = "no_reply"
                    else:
                        phase = "verify"
                    dp["upload"] = dict(progress, phase=phase)
                    self._list_for_file(dp)
                    summary = self._read_for_file(dp, pid)
                    want = presets.summarize_content(proto_v1.decode_preset_content(body))
                    if _name(dp, pid) != name or summary != want:
                        raise RuntimeError("mismatch")
                    done.append(pid)
                    uncertain = False
                dp["upload"] = dict(progress, phase="done", done=done)
                return dict(ok=True, done=done)
            except RuntimeError as exc:
                dp["upload"] = dict(progress, phase="error", error=str(exc), done=done)
                return dict(ok=False, error=str(exc), done=done, unknown=uncertain)
            finally:
                dp["status"] = "idle"

    def save_preset_file(self, preset_id):
        with self._lock:
            dp = self._state["device_presets"]
            if dp["status"] not in ("idle", "error"):
                return _fail("busy")
            name = _name(dp, preset_id)
            if not name:
                return _fail("read")
            dp["status"] = "export"
            try:
                self._ready_file(dp, False)
                summary = self._read_for_file(dp, preset_id)
                data = pf.from_summary(name, summary, self._state["model"].get("fw_version"))
            except (RuntimeError, ValueError):
                return _fail("read")
            finally:
                dp["status"] = "idle"
        filename = re.sub(r'[\\/:*?"<>|\x00-\x1f]', "_", name).strip(" .") or "preset"
        try:
            path = self._pick_save(filename+".json")
            if not path:
                return {"cancelled": True}
            _write(path, data)
            return {"ok": True, "saved": True}
        except (OSError, ValueError):
            return _fail("file")
