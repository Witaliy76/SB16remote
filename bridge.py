"""Python ↔ JS bridge for the SB16 Pult (testable without a pywebview window).

Serial-thread callbacks never call window.evaluate_js — the UI is driven by
JS polling of get_state() / get_meters().
"""

from __future__ import annotations

import json
import math
import threading
import time
from dataclasses import replace
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Union

import console_filter as cf
import console_reader as cr
import labels
import meters as meters_registry
import presets as device_presets
import preset_rc5 as rc5
import proto_v1
import calibration
import input_panel
import load_poll as lp
import param_write
import transport as tr
import ui_model
from demo_module import FakeModule, DemoConsoleReader, make_demo_transport_hooks
from ui_settings import load_settings, save_settings
from volume_ui import (
    VOLUME_HINT_LOCKED,
    VOLUME_MAX_DB,
    VOLUME_MIN_DB,
    balance_thumb,
    clamp_volume_cdb_core,
    cdb_to_db,
    db_to_cdb,
    fader_thumb_cdb,
    format_volume_readout,
    merge_volume_fields,
    snap_fader_cdb,
    volume_dict,
)

METERS_STALE_S = 2.0
LOAD_STALE_AFTER_S = lp.LOAD_STALE_AFTER_S
NO_REPLY_S = 3.0
LOG_KEEP = 2000
_PARAM_ERROR_TEXT = {
    "busy": "модуль занят",
    "bad_arg": "отклонено",
    "unauthorized": "нет права",
    "conflict": "конфликт",
    "rate_limited": "слишком часто",
    "stale_layout": "модель устарела",
    "stale_epoch": "модель устарела",
    "stale_session": "сессия устарела",
    "stale_boot": "модуль перезагрузился",
    "read_only": "только чтение",
    "hidden": "скрытый параметр",
    "service": "служебный параметр",
    "timeout": "нет ответа",
    "unconfirmed": "нет подтверждения",
    "ambiguous": "уточнение",
    "not_sent": "не отправлено",
    "unknown": "нет в модели",
    "offline": "нет связи",
    "failed": "ошибка модуля",
    "unsupported": "не поддерживается",
    "protected": "нельзя отключить",
    "no_blocks": "нет каталога блоков",
    "block_desc_unavailable": "нет каталога блоков",
    "state_unavailable": "нет состояния модуля",
    "recovery_failed": "запись заблокирована",
    "no_model": "нет модели",
}
# Source tag for engineering-console lines (read-only UART, step 4b).
CONSOLE_SRC = "UART"
# Demo console pseudo-port (never a real COM: nothing is opened in demo).
DEMO_CONSOLE_PORT = "DEMO-CONSOLE"


class PultBridge:
    """State + API exposed to the UI.

    Volume / mute / balance stay locked until the first DSP_VOLUME of the
    session. User actions go through apply_volume / nudge_volume; the bridge
    owns intent vs reported state (no snap-back).
    """

    def __init__(
        self,
        *,
        demo: bool = False,
        volume_on_subscribe: bool = False,
        demo_model_version: int = 1,
        v1_handshake: bool = False,
        demo_admin: bool = False,
        demo_mono: bool = True,
        demo_adaptive_eq: bool = False,
        demo_new_cards: bool = False,
        demo_peaks: Optional[str] = None,
        demo_inputs: bool = False,
        demo_calibration: Optional[str] = None,
        clock: Optional[Callable[[], float]] = None,
        transport_factory: Optional[Callable[..., tr.PultTransport]] = None,
        settings_path: Optional[Union[str, Path]] = None,
        console_factory: Optional[Callable[..., cr.ConsoleReader]] = None,
        console_probe: Optional[Callable[[], list]] = None,
    ) -> None:
        self._clock = clock or time.monotonic
        self.demo = bool(demo)
        self.volume_on_subscribe = bool(volume_on_subscribe)
        # Demo only: 1 emulates the v0.1 model messages, 0 emulates today's v0
        # firmware (which does not answer them at all).
        self.demo_model_version = 1 if int(demo_model_version) >= 1 else 0
        # §1.1 handshake. Off by default: it sends four extra requests that a
        # module without PROTOCOL_INFO would only answer UNSUPPORTED.
        self.v1_handshake = bool(v1_handshake)
        self.demo_admin = bool(demo_admin) and self.demo and self.v1_handshake
        # Demo only: False emulates firmware 0.1.1, which has no Mono block.
        self.demo_mono = bool(demo_mono)
        self._scope_caps = (1 << 25) if demo and demo_mono else 0
        self.demo_adaptive_eq = bool(demo_adaptive_eq or demo_new_cards)
        self.demo_new_cards = demo_new_cards
        self.demo_peaks = demo_peaks
        self._cal_sim = calibration.Simulator(demo_calibration) if demo and demo_calibration else None
        self._demo_inputs = input_panel.Demo() if demo and demo_inputs else None
        self._lock = threading.Lock()
        self._window_minimized = False
        self._transport: Optional[tr.PultTransport] = None
        self._demo_module: Optional[FakeModule] = None
        # Last complete v0.1 model (model_session.Model); never sent to js_api.
        self._model: Optional[object] = None
        # Its column form, built once per epoch and handed out by get_model().
        self._model_epoch = -1
        self._model_columns: Optional[list] = None
        self._transport_factory = transport_factory
        self._settings_path = Path(settings_path) if settings_path else None

        # Read-only UART console (step 4b) — own thread, own port, never writes.
        self._console_factory = console_factory
        self._console_probe = console_probe
        self._console: Optional[cr.ConsoleReader] = None
        self._console_port = ""

        self._state: Dict[str, Any] = self._fresh_state()
        self._log_seq = 0
        self._log_dropped = 0
        # Highest seq actually handed to the UI (see _evict_logs_unlocked).
        self._log_served_seq = 0
        # Lines lost inside Python before the UI fetched them (counted as "вытеснено").
        self._log_missed = 0
        self._console_logs: List[dict] = []
        self._console_derive = cf.ConsoleDeriveState()
        self._link_journal_status = ""
        self._link_port_announced = ""
        self._module_replied_logged = False
        self._action_defer: Dict[str, dict] = {}
        self._sound_overload_base: Optional[int] = None
        self._sound_clips_base: Optional[int] = None
        self._sound_pending: Dict[str, int] = {"overload": 0, "clips": 0}
        self._sound_last_emit: Dict[str, float] = {}
        self._module_ext_window_at = 0.0
        self._module_ext_pending: Dict[str, float] = {}
        self._compression_log = None
        self._param_action_from: Dict[str, float] = {}
        self._refusal_last: Dict[str, tuple] = {}
        self._vol_journal: Optional[Dict[str, int]] = None
        # Peak-hold for get_meters(): max peak since previous get_meters() call.
        self._peak_acc: Optional[List[Optional[float]]] = None  # [L, R]
        self._last_meters_out: Optional[dict] = None

        # Volume lock / intent (bridge-owned, unit-testable).
        self._vol_locked = True
        self._vol_reported: Optional[Dict[str, int]] = None
        self._vol_intent: Optional[Dict[str, int]] = None
        self._vol_intent_gen = 0
        self._vol_ack_await_echo = False
        self._vol_ack_gen: Optional[int] = None
        self._vol_gesture = False
        self._vol_gesture_moved = False
        self._vol_link_was_no_reply = False
        # Monotonic counter for UI stale-result rejection (js_api thread races).
        self._user_seq = 0
        # Per-id write confirmation: confirmed value, pending target, error text.
        self._param_write: Dict[str, dict] = {}
        self._param_write_gen: Dict[str, int] = {}
        self._blocks_catalog: Optional[dict] = None
        self._block_write: Dict[str, dict] = {}
        self._bypass_write: Dict[str, Any] = {}
        # EQ curve freshness is the config epoch and the session, not a timer.
        self._eq_config_epoch = 0
        self._eq_curve_epoch = 0
        self._eq_curve_session: Optional[tuple] = None

        self._cbs = tr.TransportCallbacks(
            on_connection=self._on_connection,
            on_pong=self._on_pong,
            on_volume=self._on_volume,
            on_meters=self._on_meters,
            on_event=self._on_event,
            on_log=self._on_log,
            on_stats=self._on_stats,
            on_error=self._on_error,
            on_volume_ack=self._on_volume_ack,
            on_model=self._on_model,
            on_link=self._on_link if self.v1_handshake else None,
            on_meter_list=self._on_meter_list,
            on_bypass=self._on_bypass,
            on_device_presets=self._on_device_presets,
            on_load=self._on_load,
            on_load_diag=self._on_load_diag,
            on_param=self._on_param,
            on_param_ack=self._on_param_ack,
            on_blocks=self._on_blocks,
            on_block=self._on_block,
            on_block_ack=self._on_block_ack,
            on_eq_curve=self._on_eq_curve,
            on_eq_curve_diag=self._on_eq_curve_diag,
            eq_config_revision=lambda: int(self._eq_config_epoch),
            on_bypass_ack=self._on_bypass_ack,
        )

    def _fresh_state(self) -> Dict[str, Any]:
        return {
            "demo": self.demo,
            "port_mode": "auto",
            "port_manual": "",
            "opened_port": "",
            "port_open": False,
            "port_opened_at": 0.0,
            "connected": False,
            "link_status": "offline",  # offline | waiting | no_reply | online
            "firmware": "",
            "format": None,
            "meters": None,
            "meters_at": 0.0,
            "volume": None,
            "last_frame_at": 0.0,
            # v0.1 model read (CAPS -> DESC -> STATE). Step 2-1 has no UI for it,
            # so only a small summary is kept: the full model holds frozen
            # dataclasses that are not JSON-serializable and must never reach the
            # js_api state dict. None = no complete v0.1 read this session.
            "model": None,
            "model_at": 0.0,
            # DFE v1.0 handshake result (§1.1). None = no link agreed yet.
            # A summary only: the dataclasses themselves never reach js_api.
            "link": None,
            "link_at": 0.0,
            # §19: the meter list of this session, as counts only.
            "meter_list": None,
            # §16 bypass: None = unknown; dict with available/on/… after a v1 read.
            "bypass": None,
            "bypass_write": {},
            "eq_curve": None,
            "eq_curve_at": 0.0,
            "eq_curve_diag": {},
            "load": None,
            "load_at": 0.0,
            "load_diag": self._fresh_load_diag(),
            "device_presets": self._fresh_device_presets(),
            "logs": [],
            "stats": {},
            "errors": [],
            "ports": [],
            "console": {
                "mode": "off",  # off | auto | manual (remembered choice)
                "port": "",
                "state": "off",  # off | connecting | open | busy | reconnect | stopped
                "message": "",
                "auto_port": "",
                "auto_reason": "",
                "ports": [],
                "baud": cr.CONSOLE_BAUD,
                "connected_port": "",
            },
        }

    @staticmethod
    def _fresh_load_diag() -> Dict[str, Any]:
        return {
            "available": False,
            "gate_reason": "",
            "polls_sent": 0,
            "polls_ok": 0,
            "polls_timeout": 0,
            "outstanding": False,
        }

    @staticmethod
    def _fresh_device_presets() -> Dict[str, Any]:
        return {
            "status": "idle",
            "error": None,
            "items": [],
            "max_presets": 0,
            "max_size": 0,
            "selected_id": "",
            "preview": None,
            "last_applied_id": "",
            "apply_ack": False,
            "apply_synced": False,
        }

    def _device_presets_gate_unlocked(self, st: Optional[dict] = None) -> tuple:
        state = st if st is not None else self._state
        if not self.v1_handshake:
            return False, "нужен протокол v1"
        link = state.get("link")
        if not link:
            return False, "сессия не готова"
        model = state.get("model")
        if not model:
            return False, "модель не прочитана"
        if not (int(model.get("feature_bits", 0)) & proto_v1.FEAT_PRESET_STORAGE):
            return False, "хранилище пресетов недоступно"
        if self._compute_link_status(state, self._clock()) != "online":
            return False, "нет связи"
        return True, ""

    @staticmethod
    def _device_preset_apply_allowed_unlocked(state: dict) -> tuple:
        link = state.get("link") or {}
        if not link.get("can_write"):
            return False, "Нет права записи"
        if not link.get("implicit_session") and int(link.get("role") or 0) < proto_v1.ROLE_ADMIN:
            return False, "недостаточно прав (нужен Admin)"
        return True, ""

    def get_device_presets(self) -> dict:
        with self._lock:
            st = dict(self._state)
            dp = dict(st.get("device_presets") or self._fresh_device_presets())
        ok, reason = self._device_presets_gate_unlocked(st)
        can_apply, apply_reason = self._device_preset_apply_allowed_unlocked(st)
        dp["features"] = int((st.get("model") or {}).get("feature_bits") or 0)
        dp["available"] = ok
        dp["gate_reason"] = reason if not ok else ""
        dp["can_apply"] = ok and can_apply
        dp["apply_denied_reason"] = apply_reason if ok and not can_apply else ""
        return dp

    def refresh_device_presets(self) -> dict:
        ok, reason = False, ""
        with self._lock:
            ok, reason = self._device_presets_gate_unlocked()
            if not ok:
                return {"ok": False, "error": reason}
            dp = self._state.setdefault("device_presets", self._fresh_device_presets())
            if dp.get("status") not in ("idle", "error"):
                return {"ok": False, "error": "операция уже выполняется"}
            dp["status"] = "list"
            dp["error"] = None
            t = self._transport
        if t is None or not t.request_device_preset_list():
            with self._lock:
                dp = self._state.setdefault("device_presets", self._fresh_device_presets())
                dp["status"] = "error"
                dp["error"] = "не удалось начать чтение списка"
            return {"ok": False, "error": "не удалось начать чтение списка"}
        return {"ok": True}

    def read_device_preset(self, preset_id: Any) -> dict:
        try:
            pid = device_presets.preset_id_from_hex(str(preset_id or ""))
        except ValueError as exc:
            return {"ok": False, "error": str(exc)}
        with self._lock:
            ok, reason = self._device_presets_gate_unlocked()
            if not ok:
                return {"ok": False, "error": reason}
            dp = self._state.setdefault("device_presets", self._fresh_device_presets())
            if dp.get("status") not in ("idle", "error"):
                return {"ok": False, "error": "операция уже выполняется"}
            dp["status"] = "preview"
            dp["error"] = None
            dp["selected_id"] = device_presets.preset_id_hex(pid)
            dp["preview"] = None
            t = self._transport
        if t is None or not t.request_device_preset_read(pid):
            with self._lock:
                dp = self._state.setdefault("device_presets", self._fresh_device_presets())
                dp["status"] = "error"
                dp["error"] = "не удалось начать чтение пресета"
            return {"ok": False, "error": "не удалось начать чтение пресета"}
        return {"ok": True, "id": device_presets.preset_id_hex(pid)}

    def store_preset(self, op, slot_id, request_id, name, immediate):
        """One command. ACK and durable completion are separate observations."""
        with self._lock:
            dp = self._state.get("device_presets") or {}
            slots = dp.get("meta", {}).get("slots", [])
            if (not self._device_presets_gate_unlocked()[0]
                    or not self._device_preset_apply_allowed_unlocked(self._state)[0]
                    or dp.get("status") not in ("idle", "error")
                    or not any(s["id"] == slot_id and (op == "save" or s["populated"]) for s in slots)):
                return {"ok": False}
            t = self._transport
            if not t or op not in ("save", "rename", "delete"):
                return {"ok": False}
            dp.update(status="store", storage=None, store_ack=None, error=None,
                      request_id=request_id, target=slot_id, operation={"save":1,"rename":3,"delete":4}[op])
        try:
            ok = t.request_preset_store(op, bytes.fromhex(slot_id), bytes.fromhex(request_id),
                                        name, bool(immediate))
        except (ValueError, TypeError, AttributeError):
            ok = False
        if not ok:
            with self._lock:
                dp["status"] = "idle"
        return {"ok": ok}

    def apply_device_preset(self, preset_id: Any) -> dict:
        try:
            pid = device_presets.preset_id_from_hex(str(preset_id or ""))
        except ValueError as exc:
            return {"ok": False, "error": str(exc)}
        with self._lock:
            ok, reason = self._device_presets_gate_unlocked()
            if not ok:
                return {"ok": False, "error": reason}
            ok_role, role_err = self._device_preset_apply_allowed_unlocked(self._state)
            if not ok_role:
                return {"ok": False, "error": role_err}
            dp = self._state.setdefault("device_presets", self._fresh_device_presets())
            slots = (dp.get("meta") or {}).get("slots", [])
            if any(s["id"] == pid.hex() and s.get("state") == "error" for s in slots):
                return {"ok": False, "error": "ошибка чтения пресета"}
            if dp.get("status") not in ("idle", "error"):
                return {"ok": False, "error": "операция уже выполняется"}
            dp["status"] = "applying"
            dp["error"] = None
            dp["apply_ack"] = False
            dp["apply_synced"] = False
            dp["selected_id"] = device_presets.preset_id_hex(pid)
            t = self._transport
        if t is None or not t.request_device_preset_apply(pid):
            with self._lock:
                dp = self._state.setdefault("device_presets", self._fresh_device_presets())
                dp["status"] = "error"
                dp["error"] = "не удалось отправить применение"
            return {"ok": False, "error": "не удалось отправить применение"}
        return {"ok": True, "id": device_presets.preset_id_hex(pid)}

    def _on_device_presets(self, msg: dict) -> None:
        kind = msg.get("kind")
        with self._lock:
            dp = self._state.setdefault("device_presets", self._fresh_device_presets())
            if kind == "invalidated":
                fresh = self._fresh_device_presets()
                fresh["selected_id"] = dp.get("selected_id") or ""
                self._state["device_presets"] = fresh
                return
            if kind == "storage":
                if msg["phase"] in (3, 4):
                    dp["refresh"] = self._clock()
                if (msg["request_id"] == dp.get("request_id") and msg["preset_id"] == dp.get("target")
                        and msg["operation"] == dp.get("operation")):
                    if (dp.get("storage") or {}).get("phase") not in (3, 4):
                        dp["storage"] = msg
                return
            if kind == "store_ack":
                if msg["request_id"] == dp.get("request_id"):
                    dp.update(status="idle", store_ack=msg)
                return
            if kind == "list":
                dp["meta"] = msg.get("meta", {})
                dp["read_at"] = self._clock()
                dp["status"] = "idle"
                dp["items"] = list(msg.get("items") or [])
                dp["max_presets"] = int(msg.get("max_presets") or 0)
                dp["max_size"] = int(msg.get("max_size") or 0)
                dp["error"] = None
            elif kind == "preview":
                dp["status"] = "idle"
                dp["preview"] = {
                    "id": msg.get("id", ""),
                    "size": int(msg.get("size") or 0),
                    "summary": dict(msg.get("summary") or {}),
                }
                dp["selected_id"] = msg.get("id") or dp.get("selected_id", "")
                dp["error"] = None
            elif kind == "apply_ack":
                dp["apply_ack"] = True
                dp["error"] = None
            elif kind == "applied":
                dp["status"] = "idle"
                dp["apply_synced"] = True
                dp["last_applied_id"] = msg.get("id") or ""
                dp["apply_ack"] = True
                dp["error"] = None
                self._append_log(
                    "LOG",
                    f"пресет устройства применён: {msg.get('id', '')}",
                    cat="action",
                )
            elif kind == "error":
                dp["status"] = "error"
                dp["error"] = str(msg.get("detail") or "ошибка пресета")
                self._append_log(
                    "WARN",
                    f"пресеты устройства ({msg.get('op', '?')}): {dp['error']}",
                    cat="action",
                )

    # ---- lifecycle --------------------------------------------------------

    def start(self) -> None:
        self.refresh_ports()
        self._start_transport()
        # The pult never opens the console on startup: only the remembered
        # choice is preselected; the user's "Подключить" opens it.
        self._preselect_console()

    def _preselect_console(self) -> None:
        s = load_settings(self._settings_path)
        with self._lock:
            cons = self._state.setdefault("console", {})
            self._refresh_console_ports_unlocked()
            mode = s.get("console_mode")
            if mode not in ("auto", "manual"):
                cons["mode"] = "off"
                cons["port"] = ""
                return
            if mode == "auto" and not cons.get("auto_port"):
                cons["mode"] = "off"
                cons["port"] = ""
                return
            cons["mode"] = mode
            cons["port"] = s.get("console_port") or ""
            cons["state"] = "off"
            cons["message"] = ""
            cons["connected_port"] = ""

    def stop(self) -> None:
        self._stop_console_reader()
        if self._transport is not None:
            self._transport.stop()
            self._transport = None
        with self._lock:
            self._clear_session_unlocked()
            self._state["port_open"] = False
            self._state["opened_port"] = ""
            self._state["port_opened_at"] = 0.0

    def close(self) -> None:
        """Window closing: stop transport so DSP_SUBSCRIBE(0,0) is sent."""
        self.stop()
        if self._cal_sim:
            self._cal_sim.close()
            self._cal_sim = None

    def _start_transport(self) -> None:
        if self._transport is not None:
            self._transport.stop()
            self._transport = None

        with self._lock:
            self._clear_session_unlocked()
            mode = self._state["port_mode"]
            manual = self._state["port_manual"]

        kwargs: Dict[str, Any] = {"callbacks": self._cbs, "clock": self._clock}
        if self.demo:
            mod, factory, find_port, _ = make_demo_transport_hooks(
                FakeModule(
                    volume_on_subscribe=self.volume_on_subscribe,
                    model_version=self.demo_model_version,
                    v1_handshake=self.v1_handshake,
                    demo_admin=self.demo_admin,
                    mono=self.demo_mono,
                    adaptive_eq=self.demo_adaptive_eq, new_cards=self.demo_new_cards,
                    peaks=self.demo_peaks,
                )
            )
            self._demo_module = mod
            kwargs["serial_factory"] = factory
            kwargs["find_port"] = find_port
        else:
            self._demo_module = None

        if self.v1_handshake:
            role = (
                proto_v1.ROLE_ADMIN
                if self.demo_admin
                else proto_v1.ROLE_CONTROLLER
            )
            kwargs["requested_session_role"] = role

        if self._transport_factory is not None:
            self._transport = self._transport_factory(**kwargs)
        else:
            self._transport = tr.PultTransport(**kwargs)

        port = None if mode == "auto" else (manual or None)
        self._transport.start(port=port)

    def _clear_session_unlocked(self) -> None:
        """Clear live telemetry that must not survive disconnect / BOOTED / port switch."""
        self._state["connected"] = False
        self._state["firmware"] = ""
        self._state["format"] = None
        self._state["meters"] = None
        self._state["meters_at"] = 0.0
        self._state["volume"] = None
        self._state["last_frame_at"] = 0.0
        # §4.3: after a reconnect the whole of §1 repeats; the link summary of the
        # old connection must not survive it.
        self._state["link"] = None
        self._state["link_at"] = 0.0
        self._state["meter_list"] = None
        self._state["bypass"] = None
        self._state["bypass_write"] = {}
        self._bypass_write = {}
        self._state["eq_curve"] = None
        self._state["eq_curve_at"] = 0.0
        self._state["eq_curve_diag"] = {}
        self._state["load"] = None
        self._state["load_at"] = 0.0
        self._state["load_diag"] = self._fresh_load_diag()
        # The model's numbering is valid for one session only (D-103).
        self._state["model"] = None
        self._state["model_at"] = 0.0
        self._model = None
        self._model_epoch = -1
        self._model_columns = None
        self._param_write = {}
        self._param_write_gen = {}
        self._compression_log = None
        self._param_action_from = {}
        self._module_ext_pending = {}
        self._peak_acc = None
        self._last_meters_out = None
        self._lock_volume_unlocked()

    def _lock_volume_unlocked(self) -> None:
        """Lock controls and drop any local intent (never replay after lock events)."""
        self._vol_locked = True
        self._vol_reported = None
        self._vol_journal = None
        self._vol_intent = None
        self._vol_ack_await_echo = False
        self._vol_ack_gen = None
        self._vol_gesture = False
        self._vol_gesture_moved = False
        self._state["volume"] = None

    def _discard_transport_volume(self) -> None:
        t = self._transport
        if t is not None:
            t.discard_volume()

    def _note_frame(self) -> None:
        now = self._clock()
        self._state["connected"] = True
        self._state["last_frame_at"] = now

    def _compute_link_status(self, st: dict, now: float) -> str:
        if not st.get("port_open"):
            return "offline"
        last = float(st.get("last_frame_at") or 0.0)
        opened = float(st.get("port_opened_at") or 0.0)
        if last > 0.0:
            if (now - last) >= NO_REPLY_S:
                return "no_reply"
            return "online"
        # Port open, never seen a frame yet.
        ref = opened if opened > 0.0 else now
        if (now - ref) >= NO_REPLY_S:
            return "no_reply"
        return "waiting"

    def _meters_stale(self, now: float) -> bool:
        meters = self._state.get("meters")
        meters_at = float(self._state.get("meters_at") or 0.0)
        if meters is None or meters_at <= 0:
            return True
        return (now - meters_at) >= METERS_STALE_S

    @staticmethod
    def _max_peak(a: Optional[float], b: Optional[float]) -> Optional[float]:
        if a is None:
            return b
        if b is None:
            return a
        return a if a >= b else b

    def _accumulate_peaks_unlocked(self, m: dict) -> None:
        peaks = m.get("out_peak_db") or [None, None]
        if self._peak_acc is None:
            self._peak_acc = [None, None]
        for i in (0, 1):
            v = peaks[i] if i < len(peaks) else None
            self._peak_acc[i] = self._max_peak(self._peak_acc[i], v)

    def _effective_volume_unlocked(self) -> Optional[Dict[str, int]]:
        if self._vol_locked:
            return None
        if self._vol_intent is not None:
            return dict(self._vol_intent)
        if self._vol_reported is not None:
            return dict(self._vol_reported)
        return None

    def _volume_ui_unlocked(self) -> dict:
        locked = self._vol_locked
        eff = self._effective_volume_unlocked()
        cdb = None if eff is None else int(eff["volume_cdb"])
        mute = None if eff is None else int(eff["mute"])
        bal = None if eff is None else int(eff["balance_db"])
        return {
            "locked": locked,
            "hint": VOLUME_HINT_LOCKED if locked else "",
            "volume_cdb": cdb,
            "mute": mute,
            "balance_db": bal,
            "readout": format_volume_readout(cdb, locked=locked),
            "fader_cdb": None if cdb is None else fader_thumb_cdb(cdb),
            "balance_thumb": None if bal is None else balance_thumb(bal),
            "has_intent": self._vol_intent is not None,
            "gesture": self._vol_gesture,
            "intent_gen": self._vol_intent_gen,
            "user_seq": self._user_seq,
        }

    def _base_for_merge_unlocked(self) -> Optional[Dict[str, int]]:
        """Latest known triple for unchanged fields (intent preferred, else reported)."""
        if self._vol_intent is not None:
            return dict(self._vol_intent)
        if self._vol_reported is not None:
            return dict(self._vol_reported)
        return None

    def _queue_set_volume_unlocked(self, triple: Dict[str, int]) -> bool:
        if self._vol_locked:
            return False
        self._vol_intent_gen += 1
        gen = self._vol_intent_gen
        self._vol_intent = triple
        self._vol_ack_await_echo = False
        self._vol_ack_gen = None
        t = self._transport
        if t is None:
            return False
        t.set_volume(
            triple["volume_cdb"], triple["mute"], triple["balance_db"], gen=gen
        )
        return True

    # ---- JS API -----------------------------------------------------------

    def spectrum_frame(self):
        transport = self._transport
        if self.demo or self._window_minimized or transport is None:
            return None

        def visible():
            return transport is self._transport and not self._window_minimized

        data = transport.spectrum_frame(visible)
        return data if visible() and transport.spectrum_available() else None

    def scope_pair(self):
        """No bridge lock across the wait for the dedicated serial thread."""
        transport = self._transport
        if self.demo or transport is None or not transport.scope_available():
            return None
        data = transport.scope_pair()
        if transport is self._transport and transport.scope_available():
            return data
        return None

    def demo_scope_pair(self):
        """Read the demo input snapshot only. No transport requests."""
        with self._lock:
            mod = self._demo_module
            if not (self.demo and self._scope_caps & (1 << 25) and mod is not None):
                return None
            frame = mod.signal.frame
            return frame[1] if frame and time.monotonic() - frame[0] < .5 else None

    def calibration_command(self, action, data=None):
        t = self._transport
        if self.demo:
            channel = self._cal_sim
        else:
            channel = t.cal if t and t.calibration_available() else None
        if channel is None:
            return dict(code=3)
        if action == 8 and data is not None:
            # One webview round trip. A lost session still needs GET_STATE.
            calibration.execute(channel, 7, data)
        return calibration.execute(channel, action, data)

    def select_input(self, number):
        if self.get_state()["link_status"] != "online":
            return False
        if self.demo:
            return bool(self._demo_inputs and self._demo_inputs.select(number, self._clock()))
        transport = self._transport
        return bool(transport and transport.select_input(number))

    def get_state(self) -> dict:
        with self._lock:
            now = self._clock()
            self._flush_action_defer_unlocked(now)
            self._flush_module_external_batch_unlocked(now)
            self._note_sound_counters_unlocked(now)
            st = dict(self._state)
            if self.demo and self.demo_mono and self._demo_module is not None:
                st["demo_scope_caps"] = self._scope_caps
            elif not self.demo and self._transport is not None:
                st["spectrum_available"] = self._transport.spectrum_available()
                st["scope_pair_available"] = self._transport.scope_available()
            st["calibration"] = bool(self._cal_sim or (not self.demo and
                getattr(self._transport, "calibration_available", lambda: False)()))
            if self._demo_inputs:
                st["inputs"] = self._demo_inputs.read(now)
            elif not self.demo and getattr(self._transport, "inputs_available", lambda: False)():
                st["inputs"] = self._transport.inputs.snapshot()
            meters = st.get("meters")
            meters_at = float(st.get("meters_at") or 0.0)
            logs = st.get("logs") or []
            link = self._compute_link_status(st, now)
            self._update_link_journal_unlocked(link, st)
            # Lock + drop intent when the link goes silent (no replay).
            if link == "no_reply" and not self._vol_link_was_no_reply:
                self._vol_link_was_no_reply = True
                self._lock_volume_unlocked()
                need_discard = True
            else:
                need_discard = False
            if link != "no_reply":
                self._vol_link_was_no_reply = False
            st["volume"] = None if self._vol_reported is None else dict(self._vol_reported)
            st["volume_ui"] = self._volume_ui_unlocked()
            st["user_seq"] = self._user_seq
            st["param_live"] = self._param_live_unlocked()
            st["block_live"] = self._block_live_unlocked()
            self._patch_block_columns_unlocked()
            st["log_meta"] = {
                "last_seq": self._log_seq,
                "dropped": self._log_dropped,
                "missed": self._log_missed,
                "buffered": len(logs) + len(self._console_logs),
            }
            stale = cf.status_stale(now, self._console_derive.last_status_at)
            st["console_journal_now"] = cf.format_now_line(
                self._console_derive.last_status, stale
            )
            st["console"] = dict(st.get("console") or {})
            reader = self._console
            if reader is not None:
                try:
                    live = reader.snapshot()
                except Exception:
                    live = None
                if live:
                    st["console"]["state"] = str(live.get("state") or "off")
                    st["console"]["message"] = str(live.get("message") or "")
                    st["console"]["lines"] = int(live.get("lines") or 0)
                    st["console"]["retry_in"] = float(live.get("retry_in") or 0.0)
                    st["console"]["connected_port"] = str(
                        live.get("port") or st["console"].get("connected_port") or ""
                    )
            else:
                st["console"]["lines"] = 0
            # Full log list is fetched via get_logs(after_seq) — not on every poll.
            st.pop("logs", None)
        if need_discard:
            self._discard_transport_volume()
        if meters is not None and meters_at > 0 and (now - meters_at) >= METERS_STALE_S:
            meters = None
        st["meters"] = meters
        load = st.get("load")
        raw_at = st.get("load_at")
        # Monotonic 0 is a real sample time. Only a missing timestamp is absent.
        has_at = isinstance(raw_at, (int, float)) and not isinstance(raw_at, bool)
        diag = st.get("load_diag") or {}
        status = "unavailable"
        if load is not None and has_at and (now - float(raw_at)) >= LOAD_STALE_AFTER_S:
            load = None
            status = "stale"
        elif load is not None and load.get("measured") is False:
            status = "waiting"
        elif load is not None:
            status = "live"
        elif diag.get("available"):
            status = "waiting"
        st["load"] = load
        st["load_status"] = status
        eq = st.get("eq_curve")
        eq_diag = st.get("eq_curve_diag") or {}
        link_now = st.get("link") or {}
        session_now = (
            int(link_now.get("session_id") or 0),
            int(link_now.get("boot_id") or 0),
        )
        eq_status = "unavailable"
        if eq is not None and self._eq_curve_session is None:
            self._eq_curve_session = session_now
        if eq is not None and session_now != self._eq_curve_session:
            eq = None
            self._state["eq_curve"] = None
            self._eq_curve_session = None
            eq_status = "unavailable"
        elif eq is not None and self._eq_config_epoch != self._eq_curve_epoch:
            eq_status = "outdated"
        elif eq is not None:
            eq_status = "live"
        elif eq_diag.get("outstanding") or eq_diag.get("pending_final"):
            eq_status = "pending"
        elif eq_diag.get("exhausted"):
            eq_status = "unavailable"
        elif eq_diag.get("available"):
            eq_status = "waiting"
        st["eq_curve"] = eq
        st["eq_curve_status"] = eq_status
        st["bypass_write"] = dict(self._bypass_write)
        st["link_status"] = link
        # Keep legacy "connected" aligned with online for older UI bits/tests.
        st["connected"] = link == "online"
        return st

    def get_logs(self, after_seq: Any = 0) -> dict:
        """Return log lines with seq > after_seq (incremental poll)."""
        try:
            after = int(after_seq or 0)
        except (TypeError, ValueError):
            after = 0
        with self._lock:
            main = self._state.get("logs") or []
            cons = self._console_logs
            lines: List[dict] = []
            i = j = 0
            while i < len(main) or j < len(cons):
                take_main = j >= len(cons) or (
                    i < len(main)
                    and int(main[i].get("seq") or 0)
                    <= int(cons[j].get("seq") or 0)
                )
                if take_main:
                    if int(main[i].get("seq") or 0) > after:
                        lines.append(dict(main[i]))
                    i += 1
                else:
                    if int(cons[j].get("seq") or 0) > after:
                        lines.append(dict(cons[j]))
                    j += 1
            if lines:
                self._log_served_seq = max(
                    self._log_served_seq, int(lines[-1].get("seq") or 0)
                )
            return {
                "lines": lines,
                "last_seq": self._log_seq,
                "dropped": self._log_dropped,
                "missed": self._log_missed,
                "buffered": len(main) + len(cons),
            }

    def clear_logs(self) -> dict:
        with self._lock:
            self._state["logs"] = []
            self._console_logs = []
            self._log_missed = 0
            self._log_served_seq = self._log_seq
            return {
                "ok": True,
                "last_seq": self._log_seq,
                "dropped": self._log_dropped,
                "missed": 0,
            }

    def get_ui_languages(self) -> dict:
        from ui_settings import language_catalogs
        return language_catalogs()

    def get_ui_settings(self) -> dict:
        return load_settings(self._settings_path)

    def set_ui_settings(self, patch: Any = None) -> dict:
        data = patch if isinstance(patch, dict) else {}
        ok = save_settings(data, self._settings_path)
        return {"ok": ok, "settings": load_settings(self._settings_path)}

    def _reject_param_write_unlocked(self, param_id: str, reason: str) -> None:
        pid = str(param_id)
        self._param_write_gen[pid] = int(self._param_write_gen.get(pid, 0)) + 1
        self._param_write[pid] = {
            "status": "rejected",
            "pending": None,
            "generation": self._param_write_gen[pid],
            "error": reason,
            "error_text": _PARAM_ERROR_TEXT.get(reason, reason),
        }
        err_text = _PARAM_ERROR_TEXT.get(reason, reason)
        self._refusal_log_unlocked(
            f"param:{pid}", f"{self._param_title_unlocked(pid)}: {err_text}"
        )

    def set_param(self, param_id: Any, value: Any, compression=None) -> dict:
        """Queue one §10 write. The module's PARAM, not this call, is the value."""
        try:
            pid = str(param_id)
            number = float(value)
        except (TypeError, ValueError):
            return {"ok": False, "reason": "bad_arg"}
        if not math.isfinite(number):
            return {"ok": False, "reason": "bad_arg"}
        with self._lock:
            model = self._model
            link = self._state.get("link") or {}
            role = int(link.get("role") or 0)
            can_write = bool(link.get("can_write"))
            if model is None:
                self._reject_param_write_unlocked(pid, "no_model")
                return {"ok": False, "reason": "no_model"}
            param = model.by_id().get(pid)
            if param is None:
                self._reject_param_write_unlocked(pid, "unknown")
                return {"ok": False, "reason": "unknown"}
            reason = param_write.rejection(
                pid, int(param.flags), role=role, can_write=can_write,
            )
            if reason:
                self._reject_param_write_unlocked(pid, reason)
                return {"ok": False, "reason": reason, "id": pid}
            number = param_write.normalize_value(
                number, type_code=int(param.type), low=float(param.min), high=float(param.max),
            )
            if number is None:
                self._reject_param_write_unlocked(pid, "bad_arg")
                return {"ok": False, "reason": "bad_arg"}
            index = int(param.index)
            layout = int(model.layout_fp)
            epoch = int(model.epoch)
            known = model.value(index)
            session_id = int(link.get("session_id") or 0)
            boot_id = int(link.get("boot_id") or 0)
        transport = self._transport
        if transport is None:
            with self._lock:
                self._reject_param_write_unlocked(pid, "offline")
            return {"ok": False, "reason": "offline"}
        with self._lock:
            self._param_write_gen[pid] = int(self._param_write_gen.get(pid, 0)) + 1
            wgen = int(self._param_write_gen[pid])
            if known is not None:
                # Value before the gesture; kept until its journal line is written.
                self._param_action_from.setdefault(pid, float(known))
            # Journal metadata stays local. It never changes the write intent.
            if isinstance(compression, str) and compression and len(compression) <= 64:
                self._mark_compression(pid, wgen, compression)
            self._param_write[pid] = {
                "status": "pending",
                "pending": float(number),
                "generation": wgen,
                "error": "",
                "error_text": "",
            }
        transport.queue_set_param({
            "param_id": pid,
            "index": index,
            "value": number,
            "layout_fp": layout,
            "epoch": epoch,
            "session_id": session_id,
            "boot_id": boot_id,
            "known": None if known is None else float(known),
            "generation": wgen,
        })
        return {
            "ok": True,
            "id": pid,
            "index": index,
            "value": number,
            "generation": wgen,
        }

    def set_block(self, slot_name: Any, enabled: Any) -> dict:
        """Queue SET_BLOCK for one chain slot. The module confirms in BLOCK_EVENT."""
        import block_write as bw

        name = str(slot_name or "").strip()
        try:
            on = 1 if int(enabled) else 0
        except (TypeError, ValueError):
            return {"ok": False, "reason": "bad_arg"}
        with self._lock:
            link = self._state.get("link") or {}
            role = int(link.get("role") or 0)
            can_write = bool(link.get("can_write"))
            model = self._model
            cat = self._blocks_catalog
            if model is None or cat is None:
                return {"ok": False, "reason": "no_blocks"}
            rec = next(
                (r for r in cat.get("records", []) if str(r.get("name")) == name),
                None,
            )
            if rec is None:
                return {"ok": False, "reason": "unknown", "name": name}
            flags = int(rec.get("flags") or 0)
            is_block = bool(rec.get("is_block")) if "is_block" in rec else bool(
                flags & proto_v1.SLOT_FLAG_IS_BLOCK
            )
            present = bool(rec.get("present")) if "present" in rec else bool(
                flags & proto_v1.SLOT_FLAG_PRESENT
            )
            if not is_block:
                return {"ok": False, "reason": "not_block", "name": name}
            if not present:
                return {"ok": False, "reason": "not_present", "name": name}
            reason = bw.rejection(
                can_disable=bool(rec.get("can_disable")),
                role=role,
                can_write=can_write,
                slot_name=name,
            )
            if reason:
                return {"ok": False, "reason": reason, "name": name}
            slot = int(rec["slot"])
            layout = int(model.layout_fp)
            epoch = int(model.epoch)
            session_id = int(link.get("session_id") or 0)
            boot_id = int(link.get("boot_id") or 0)
            rev = getattr(model, "state_revision", None)
            if rev is None:
                rev = int(cat.get("state_revision") or 0)
            known = 1 if rec.get("enabled") else 0
        transport = self._transport
        if transport is None:
            return {"ok": False, "reason": "offline"}
        transport.queue_set_block({
            "slot": slot,
            "slot_name": name,
            "enabled": on,
            "layout_fp": layout,
            "epoch": epoch,
            "session_id": session_id,
            "boot_id": boot_id,
            "state_revision": int(rev),
            "can_disable": bool(rec.get("can_disable")),
            "known": known,
        })
        return {"ok": True, "name": name, "slot": slot, "enabled": on}

    def set_bypass(self, on: Any) -> dict:
        """Queue §16 BYPASS write (global DSP bypass)."""
        import bypass_write as bp

        want = bp.strict_on(on)
        if want is None:
            return {"ok": False, "reason": "bad_arg"}
        with self._lock:
            link = self._state.get("link") or {}
            role = int(link.get("role") or 0)
            can_write = bool(link.get("can_write"))
            model = self._model
            bypass = self._state.get("bypass")
            if model is None:
                return {"ok": False, "reason": "no_model"}
            if bypass is None or not bypass.get("available"):
                return {"ok": False, "reason": "unavailable"}
            reason = bp.rejection(role=role, can_write=can_write)
            if reason:
                return {"ok": False, "reason": reason}
            layout = int(model.layout_fp)
            epoch = int(model.epoch)
            session_id = int(link.get("session_id") or 0)
            boot_id = int(link.get("boot_id") or 0)
            rev = int(bypass.get("state_revision") or 0)
            known = bp.strict_on(bypass.get("on"))
        transport = self._transport
        if transport is None:
            return {"ok": False, "reason": "offline"}
        transport.queue_set_bypass({
            "on": want,
            "layout_fp": layout,
            "epoch": epoch,
            "session_id": session_id,
            "boot_id": boot_id,
            "state_revision": rev,
            "known": known,
        })
        return {"ok": True, "on": want}

    def _param_live_unlocked(self) -> Optional[dict]:
        model = self._model
        if model is None:
            return None
        by_id = {}
        for param in model.params:
            value = model.value(param.index)
            extra = self._param_write.get(param.param_id) or {}
            status = str(extra.get("status") or "live")
            confirmed_val = extra.get("confirmed")
            if status in ("confirmed", "unchanged") and confirmed_val is not None:
                value = float(confirmed_val)
            link = self._state.get("link") or {}
            by_id[param.param_id] = {
                "value": None if value is None else float(value),
                "text": ui_model.format_value(param, value),
                "pending": extra.get("pending"),
                "status": status,
                "generation": extra.get("generation"),
                "error": extra.get("error") or "",
                "error_text": extra.get("error_text") or "",
                "epoch": int(model.epoch),
                "session_id": int(link.get("session_id") or 0),
            }
        rev = getattr(model, "state_revision", None)
        return {
            "epoch": int(model.epoch),
            "revision": None if rev is None else int(rev),
            "layout_fp": int(model.layout_fp),
            "by_id": by_id,
        }

    def _request_eq_curve_refresh_unlocked(self) -> None:
        transport = self._transport
        if transport is None:
            return
        refresh = getattr(transport, "request_eq_curve_refresh", None)
        if callable(refresh):
            refresh()
        else:
            transport._eq_curve.mark_dirty()

    def _merge_bypass_from_write_ack_unlocked(
        self, entry: dict, info: Optional[dict] = None,
    ) -> None:
        """Fill bypass.on from a settled write only while BYPASS_STATE is still behind."""
        if entry.get("on") is None:
            return
        bp = dict(self._state.get("bypass") or {})
        if not bp.get("available"):
            return
        kind = str(entry.get("status") or "")
        if kind in ("rejected", "unconfirmed") or entry.get("error"):
            return
        src = info if info is not None else entry
        link = self._state.get("link") or {}
        if src.get("session_id") is not None and link.get("session_id") is not None:
            if int(src["session_id"]) != int(link["session_id"]):
                return
        if src.get("boot_id") is not None and link.get("boot_id") is not None:
            if int(src["boot_id"]) != int(link["boot_id"]):
                return
        ack_on = int(entry["on"])
        device_on = int(bp.get("on") or 0)
        device_rev = int(bp.get("state_revision") or 0)
        base_rev = int(
            src.get("state_revision")
            if src.get("state_revision") is not None
            else entry.get("state_revision") or 0
        )
        if base_rev and device_rev > base_rev and device_on != ack_on:
            return
        if device_on == ack_on and device_rev >= base_rev:
            return
        bp["on"] = ack_on
        if entry.get("transitioning") is not None:
            bp["transitioning"] = int(entry["transitioning"])
        self._state["bypass"] = bp

    def _patch_block_catalog_enabled_unlocked(self, name: str, enabled: int) -> None:
        cat = self._blocks_catalog
        if cat is None or not name:
            return
        on = bool(int(enabled))
        records = []
        touched = False
        for rec in cat.get("records") or []:
            r = dict(rec)
            if str(r.get("name") or "") != name:
                records.append(r)
                continue
            touched = True
            r["enabled"] = on
            flags = int(r.get("flags") or 0)
            if on:
                flags |= proto_v1.SLOT_FLAG_ENABLED
            else:
                flags &= ~proto_v1.SLOT_FLAG_ENABLED
            r["flags"] = flags
            records.append(r)
        if not touched:
            return
        cat = dict(cat)
        cat["records"] = records
        self._blocks_catalog = cat

    def _block_live_unlocked(self) -> Optional[dict]:
        cat = self._blocks_catalog
        if cat is None:
            return None
        by_name = {}
        for rec in cat.get("records") or []:
            name = str(rec.get("name") or "")
            extra = self._block_write.get(name) or {}
            flags = int(rec.get("flags") or 0)
            is_block = bool(rec.get("is_block")) if "is_block" in rec else bool(
                flags & proto_v1.SLOT_FLAG_IS_BLOCK
            )
            present = bool(rec.get("present")) if "present" in rec else bool(
                flags & proto_v1.SLOT_FLAG_PRESENT
            )
            enabled = bool(rec.get("enabled"))
            auto_off = bool(rec.get("auto_off")) if "auto_off" in rec else bool(
                flags & proto_v1.SLOT_FLAG_AUTO_OFF
            )
            persisted = bool(rec.get("persisted")) if "persisted" in rec else bool(
                flags & proto_v1.SLOT_FLAG_PERSISTED
            )
            can_disable = bool(rec.get("can_disable"))
            effective = present and enabled and not auto_off
            by_name[name] = {
                "slot": int(rec.get("slot") or 0),
                "is_block": is_block,
                "present": present,
                "enabled": enabled,
                "can_disable": can_disable,
                "auto_off": auto_off,
                "persisted": persisted,
                "effective": effective,
                "pending": extra.get("pending"),
                "status": extra.get("status") or "live",
                "error": extra.get("error") or "",
                "error_text": extra.get("error_text") or "",
            }
        return {
            "layout_fp": int(cat.get("layout_fp") or 0),
            "revision": int(cat.get("state_revision") or 0),
            "by_name": by_name,
        }

    def _patch_block_columns_unlocked(self) -> None:
        live = self._block_live_unlocked()
        if live is None or not self._model_columns:
            return
        by_name = live.get("by_name") or {}
        for col in self._model_columns:
            name = str(col.get("slot_name") or "")
            info = by_name.get(name)
            if info is None:
                continue
            col["block"] = {
                "enabled": bool(info["enabled"]),
                "can_disable": bool(info["can_disable"]),
                "pending": info.get("pending"),
                "status": info.get("status"),
                "error_text": info.get("error_text") or "",
            }

    def get_model(self, epoch: Any = -1) -> Optional[dict]:
        """The column model for the current epoch, or None when there is none.

        The page polls this with the epoch it already holds; the answer is
        ``{"epoch": n, "changed": false}`` when nothing moved, so the full model
        crosses the bridge only when a new read produced a new epoch. That keeps
        ``get_state`` small and makes BOOTED / a new ``layout_fp`` the only
        triggers for a rebuild.
        """
        try:
            known = int(epoch)
        except (TypeError, ValueError):
            known = -1
        with self._lock:
            model = self._model
            columns = self._model_columns
            if model is None or columns is None:
                return None
            current = int(model.epoch)
            if current == known:
                return {"epoch": current, "changed": False}
            self._patch_block_columns_unlocked()
            return {
                "epoch": current,
                "changed": True,
                "proto": int(model.caps.dsp_proto_version),
                "layout_fp": int(model.layout_fp),
                "param_count": int(model.param_count),
                "slot_count": int(model.caps.slot_count),
                "feature_bits": int(model.caps.feature_bits),
                "name": model.caps.name,
                "core_version": model.caps.core_version,
                "fw_version": model.caps.fw_version,
                "read_only": not any(
                    not p.get("read_only")
                    for col in columns
                    for p in (col.get("params") or [])
                ),
                "columns": columns,
            }

    def get_meters(self) -> Optional[dict]:
        """MAX peak per channel since previous get_meters(), plus latest RMS.

        Does not overlap with get_state() peak consumption. Stale / cleared → None.
        If no new packet since last call (and not stale), returns the previous value.
        """
        with self._lock:
            now = self._clock()
            if self._meters_stale(now):
                self._peak_acc = None
                self._last_meters_out = None
                return None

            meters = self._state.get("meters") or {}
            rms = meters.get("out_rms_db")
            if self._peak_acc is None:
                # No new packet between calls — keep last value.
                return dict(self._last_meters_out) if self._last_meters_out else {
                    "out_peak_db": list(meters.get("out_peak_db") or [None, None]),
                    "out_rms_db": list(rms) if rms is not None else None,
                }

            peak = [
                self._peak_acc[0],
                self._peak_acc[1],
            ]
            out = {
                "out_peak_db": peak,
                "out_rms_db": list(rms) if rms is not None else None,
            }
            widgets = self._meter_widgets_unlocked(meters)
            if widgets is not None:
                out["widgets"] = widgets
            self._last_meters_out = out
            self._peak_acc = None
            return dict(out)

    def refresh_ports(self) -> list:
        if self.demo:
            ports = [{"device": "DEMO", "description": "Демо-модуль", "is_esp32s3": True}]
        else:
            ports = tr.list_serial_ports()
        with self._lock:
            self._state["ports"] = ports
            self._refresh_console_ports_unlocked()
        return ports

    def _refresh_console_ports_unlocked(self) -> dict:
        """Recompute console candidates (listing only — never opens a port)."""
        if self._console_probe is not None:
            try:
                ports = self._console_probe()
            except Exception:
                ports = []
            info = cr.console_port_list(
                ports, exclude_devices=[self._current_protocol_device_unlocked()]
            )
        elif self.demo:
            info = {
                "ports": [
                    {
                        "device": DEMO_CONSOLE_PORT,
                        "description": "Демо-консоль",
                        "vid": None,
                        "pid": None,
                        "vid_pid": "",
                        "bridge": "DEMO",
                        "is_bridge": True,
                    }
                ],
                "auto_port": DEMO_CONSOLE_PORT,
                "auto_reason": "",
            }
        else:
            try:
                ports = tr.list_serial_ports()
            except Exception:
                ports = []
            info = cr.console_port_list(
                ports, exclude_devices=[self._current_protocol_device_unlocked()]
            )
        cons = self._state.setdefault("console", {})
        cons["ports"] = info["ports"]
        cons["auto_port"] = info["auto_port"]
        cons["auto_reason"] = info["auto_reason"]
        return info

    def _current_protocol_device_unlocked(self) -> str:
        """Port the protocol transport currently uses (never offered as console)."""
        if self.demo:
            return "DEMO"
        st = self._state
        opened = str(st.get("opened_port") or "")
        if opened:
            return opened
        if st.get("port_mode") == "manual" and st.get("port_manual"):
            return str(st["port_manual"])
        for p in st.get("ports") or []:
            if p.get("is_esp32s3"):
                return str(p.get("device") or "")
        return ""

    def set_port(self, mode: str, device: str = "") -> dict:
        mode = "auto" if mode != "manual" else "manual"
        with self._lock:
            self._state["port_mode"] = mode
            self._state["port_manual"] = device or ""
        self._start_transport()
        return self.get_state()

    # ---- read-only UART console (step 4b) ---------------------------------

    def set_console_choice(self, mode: str, port: str = "") -> dict:
        """Remember the console choice; opening it is a separate user action.

        The pult never opens the console by itself (no modal on startup), so
        this only stores and reports the selection.
        """
        m = "auto" if str(mode) == "auto" else ("manual" if str(mode) == "manual" else "off")
        with self._lock:
            cons = self._state.setdefault("console", {})
            self._refresh_console_ports_unlocked()
            if m == "auto" and not cons.get("auto_port"):
                m = "off"
            cons["mode"] = m
            cons["port"] = "" if m == "auto" else (str(port) if m == "manual" else "")
            cons["connected_port"] = self._console_port if self._console is not None else ""
            saved = {"console_mode": m, "console_port": cons["port"]}
        save_settings(saved, self._settings_path)
        return self.get_state()

    def connect_console(self) -> dict:
        """Open the console port selected by the user (modal already confirmed)."""
        with self._lock:
            cons = self._state.setdefault("console", {})
            self._refresh_console_ports_unlocked()
            mode = str(cons.get("mode") or "off")
            choice = str(cons.get("port") or "")
            device = str(cons.get("auto_port") or "") if mode == "auto" else choice
            if mode == "off" or not device:
                return {"ok": False, "error": "no_port", "console": dict(cons)}
            self._console_port = device
            cons["connected_port"] = device
        self._start_console_reader(device)
        return {"ok": True, "port": device, "console": self._console_snapshot()}

    def disconnect_console(self) -> dict:
        """Close the console and stop auto-reconnect ("Отключить")."""
        self._stop_console_reader()
        with self._lock:
            cons = self._state.setdefault("console", {})
            cons["connected_port"] = ""
            cons["state"] = "off"
            cons["message"] = ""
        return {"ok": True, "console": self._console_snapshot()}

    def _console_snapshot(self) -> dict:
        with self._lock:
            return dict(self._state.setdefault("console", {}))

    def _start_console_reader(self, device: str) -> None:
        self._stop_console_reader()
        with self._lock:
            cons = self._state.setdefault("console", {})
            cons["state"] = "connecting"
            cons["message"] = ""
        factory = self._console_factory
        kwargs: Dict[str, Any] = {
            "port": device,
            "on_lines": self._on_console_lines,
            "on_status": self._on_console_status,
        }
        try:
            if factory is not None:
                reader = factory(**kwargs)
            elif self.demo:
                reader = DemoConsoleReader(**kwargs)
            else:
                reader = cr.ConsoleReader(**kwargs)
            self._console = reader
            reader.start()
        except Exception:
            # A console that cannot even be created must not touch the module link.
            with self._lock:
                cons = self._state.setdefault("console", {})
                cons["state"] = "reconnect"
                cons["message"] = f"консоль {device}: не удалось запустить"

    def _stop_console_reader(self) -> None:
        reader = self._console
        self._console = None
        self._console_port = ""
        if reader is not None:
            try:
                reader.stop()
            except Exception:
                pass

    def _on_console_status(self, status: dict) -> None:
        with self._lock:
            if self._console is None:
                # Late status from a reader the user already closed.
                return
            cons = self._state.setdefault("console", {})
            cons["state"] = str(status.get("state") or "off")
            cons["message"] = str(status.get("message") or "")
            cons["connected_port"] = str(status.get("port") or self._console_port or "")
            cons["baud"] = int(status.get("baud") or cr.CONSOLE_BAUD)
            cons["retry_in"] = float(status.get("retry_in") or 0.0)
            cons["attempt"] = int(status.get("attempt") or 0)

    def _on_console_lines(self, lines: list) -> None:
        """Console thread → log buffer, one batch per read (never calls JS)."""
        if not lines:
            return
        with self._lock:
            now = self._clock()
            load = self._state.get("load") or {}
            protocol_ovl = isinstance(load, dict) and load.get("overload_count") is not None
            for text, level in lines:
                kind = cf.classify_uart_kind(text)
                raw = {"src": CONSOLE_SRC, "kind": kind, "line": text}
                self._append_log(
                    level,
                    text,
                    raw,
                    CONSOLE_SRC,
                    cat="console",
                    kind=kind,
                )
                if kind == "status":
                    snap, derived = cf.absorb_status_line(
                        self._console_derive,
                        text,
                        now=now,
                        protocol_overload=bool(protocol_ovl),
                    )
                    _ = snap
                    for msg in derived:
                        self._append_log(
                            "LOG",
                            msg,
                            {"kind": "event", "derived": True},
                            CONSOLE_SRC,
                            cat="console",
                            kind="event",
                        )

    def apply_volume(
        self,
        volume_cdb: Any = None,
        mute: Any = None,
        balance_db: Any = None,
        gesture: Any = None,
    ) -> dict:
        """User-driven volume/mute/balance change. Never sends while locked.

        ``gesture``: ``start`` / ``move`` / ``end`` for fader or balance.
        ``start`` never sends; ``end`` sends only if a ``move`` happened
        (touch-without-move must not clamp or TX). Discrete controls omit
        ``gesture`` and always queue. Omitted fields keep the latest known
        values unmodified (even outside the slider travel).
        """
        g = None if gesture is None else str(gesture)
        with self._lock:
            self._user_seq += 1
            user_seq = self._user_seq
            if self._vol_locked:
                return {
                    "ok": False,
                    "error": "locked",
                    "user_seq": user_seq,
                    "volume_ui": self._volume_ui_unlocked(),
                }
            base = self._base_for_merge_unlocked()
            if base is None:
                return {
                    "ok": False,
                    "error": "no_base",
                    "user_seq": user_seq,
                    "volume_ui": self._volume_ui_unlocked(),
                }

            if g == "start":
                self._vol_gesture = True
                self._vol_gesture_moved = False
                return {
                    "ok": True,
                    "sent": False,
                    "user_seq": user_seq,
                    "volume_ui": self._volume_ui_unlocked(),
                }

            if g == "end" and not self._vol_gesture_moved:
                self._vol_gesture = False
                return {
                    "ok": True,
                    "sent": False,
                    "user_seq": user_seq,
                    "volume_ui": self._volume_ui_unlocked(),
                }

            if g == "move":
                self._vol_gesture = True
                self._vol_gesture_moved = True
            elif g == "end":
                self._vol_gesture = False

            v_in = None if volume_cdb is None else int(volume_cdb)
            m_in = None if mute is None else (1 if mute else 0)
            b_in = None if balance_db is None else int(balance_db)

            # Fader path snaps to 0.5 dB only on real movement / release after move.
            if v_in is not None and g in ("move", "end"):
                v_in = snap_fader_cdb(v_in)

            triple = volume_dict(*merge_volume_fields(
                base, volume_cdb=v_in, mute=m_in, balance_db=b_in
            ))
            sent = self._queue_set_volume_unlocked(triple)
            ui = self._volume_ui_unlocked()
        return {"ok": True, "sent": sent, "user_seq": user_seq, "volume_ui": ui}

    def toggle_mute(self) -> dict:
        """Flip mute from the current intent (or reported), never from a stale UI copy."""
        with self._lock:
            self._user_seq += 1
            user_seq = self._user_seq
            if self._vol_locked:
                return {
                    "ok": False,
                    "error": "locked",
                    "user_seq": user_seq,
                    "volume_ui": self._volume_ui_unlocked(),
                }
            base = self._base_for_merge_unlocked()
            if base is None:
                return {
                    "ok": False,
                    "error": "no_base",
                    "user_seq": user_seq,
                    "volume_ui": self._volume_ui_unlocked(),
                }
            new_mute = 0 if base["mute"] else 1
            triple = volume_dict(base["volume_cdb"], new_mute, base["balance_db"])
            sent = self._queue_set_volume_unlocked(triple)
            ui = self._volume_ui_unlocked()
        return {"ok": True, "sent": sent, "user_seq": user_seq, "volume_ui": ui}

    def nudge_volume(self, delta_db: float = 1.0) -> dict:
        """+1 / −1 on the current intent (or reported), clamped to [-120, 0] dB."""
        with self._lock:
            self._user_seq += 1
            user_seq = self._user_seq
            if self._vol_locked:
                return {
                    "ok": False,
                    "error": "locked",
                    "user_seq": user_seq,
                    "volume_ui": self._volume_ui_unlocked(),
                }
            base = self._base_for_merge_unlocked()
            if base is None:
                return {
                    "ok": False,
                    "error": "no_base",
                    "user_seq": user_seq,
                    "volume_ui": self._volume_ui_unlocked(),
                }
            new_cdb = clamp_volume_cdb_core(
                int(base["volume_cdb"]) + db_to_cdb(float(delta_db))
            )
            # +1 must never exceed 0 dB (already in clamp); keep mute/balance.
            if float(delta_db) > 0 and cdb_to_db(new_cdb) > VOLUME_MAX_DB:
                new_cdb = db_to_cdb(VOLUME_MAX_DB)
            if float(delta_db) < 0 and cdb_to_db(new_cdb) < VOLUME_MIN_DB:
                new_cdb = db_to_cdb(VOLUME_MIN_DB)
            triple = volume_dict(new_cdb, base["mute"], base["balance_db"])
            sent = self._queue_set_volume_unlocked(triple)
            ui = self._volume_ui_unlocked()
        return {"ok": True, "sent": sent, "user_seq": user_seq, "volume_ui": ui}

    def demo_action(self, action: str, arg: Any = None) -> dict:
        if not self.demo or self._demo_module is None:
            return {"ok": False, "error": "not_demo"}
        m = self._demo_module
        if action == "silence":
            m.set_silence(bool(arg))
        elif action == "stop_meters":
            m.stop_meters(bool(arg))
        elif action == "unplug":
            m.unplug()
        elif action == "replug":
            m.replug()
        elif action == "reboot":
            m.reboot()
        elif action == "format":
            rate, bits = 48000, 16
            if isinstance(arg, dict):
                rate = int(arg.get("rate_hz", rate))
                bits = int(arg.get("slot_bits", bits))
            m.format_change(rate, bits)
        elif action == "volume_key":
            m.console_volume_key(float(arg) if arg is not None else 1.0)
        elif action == "log":
            m.inject_log(2, str(arg) if arg else "demo log")
        else:
            return {"ok": False, "error": "unknown_action"}
        return {"ok": True, "snapshot": m.snapshot()}

    # ---- transport callbacks (serial thread — no evaluate_js) -------------

    def _on_connection(self, ok: bool, port: str) -> None:
        with self._lock:
            self._state["port_open"] = bool(ok)
            self._state["opened_port"] = port if ok else ""
            if ok:
                self._state["port_opened_at"] = self._clock()
                self._vol_link_was_no_reply = False
                if port and port != self._link_port_announced:
                    self._append_log("LOG", f"Порт {port} открыт", cat="link")
                    self._link_port_announced = port
                    self._module_replied_logged = False
            else:
                self._clear_session_unlocked()
                self._state["port_opened_at"] = 0.0
                if self._link_port_announced:
                    self._append_log(
                        "WARN", f"Порт {self._link_port_announced} закрыт", cat="link"
                    )
                self._link_journal_status = ""
                self._link_port_announced = ""
                self._module_replied_logged = False
                # The next connection starts from its own counters.
                self._sound_overload_base = None
                self._sound_clips_base = None
                self._sound_pending = {"overload": 0, "clips": 0}
                # Transport already discards volume on close; keep lock state.

    def _on_pong(self, info: dict) -> None:
        with self._lock:
            self._note_frame()
            self._state["firmware"] = info.get("fw", "")

    def _on_link(self, link) -> None:
        """The DFE v1.0 handshake of §1.1 agreed a link.

        §1.2: a PONG alone does not prove DFE — this is the point where the
        module has answered PROTOCOL_INFO, so the pult can say what it talks to.
        Only a summary is kept: the dataclasses stay out of the polled state.
        """
        session = link.session if link.session is not None else None
        summary = {
            "name": link.device.name,
            "model": link.device.model,
            "manufacturer": link.device.manufacturer,
            "serial": link.device.serial_number,
            "fw_version": link.device.fw_version,
            "boot_id": int(link.device.boot_id),
            "proto": f"{link.info.major}.{link.info.minor}.{link.info.patch}",
            "max_payload": int(link.info.max_payload),
            "max_inflight": int(link.info.max_inflight),
            "session_id": int(link.session_id),
            "implicit_session": bool(link.implicit_session),
            "role": link.granted_role,
            "can_write": bool(link.can_write),
            "heartbeat_s": int(link.heartbeat_s),
            "session_flags": 0 if session is None else int(session.session_flags),
        }
        with self._lock:
            self._state["link"] = summary
            self._state["link_at"] = self._clock()
            self._append_log(
                "LOG",
                f"DFE v1.0: {summary['name']}"
                + (f" / {summary['model']}" if summary["model"] else "")
                + f", fw {summary['fw_version']}, сессия {summary['session_id']} "
                + ("неявная" if summary["implicit_session"] else "явная")
                + f", роль {session.role_name if session is not None else 'Controller'}",
                cat="link",
            )

    def _on_model(self, model) -> None:
        """A complete v0.1 model was read.

        The model itself (frozen dataclasses) is kept aside; only a small summary
        goes into the polled state, because ``get_state`` is serialized on every
        poll. The full column model is built once per epoch here and handed out
        by ``get_model`` — that is what keeps the model off the poll path.

        Controls stay locked unless the agreed link may change sound. The
        write itself is ``set_param``; this callback only publishes the model.
        """
        link = self._state.get("link") or {}
        can_write = bool(link.get("can_write")) and int(link.get("role") or 0) >= proto_v1.ROLE_CONTROLLER
        columns = ui_model.build_columns(model, can_write=can_write)
        summary = {
            "proto": int(model.caps.dsp_proto_version),
            "layout_fp": int(model.layout_fp),
            "param_count": int(model.param_count),
            "slot_count": int(model.caps.slot_count),
            "feature_bits": int(model.caps.feature_bits),
            "name": model.caps.name,
            "core_version": model.caps.core_version,
            "fw_version": model.caps.fw_version,
            "epoch": int(model.epoch),
            "columns": len(columns),
        }
        rev = getattr(model, "state_revision", None)
        if rev is not None:
            summary["state_revision"] = int(rev)
        missing = labels.missing_labels(p.param_id for p in model.params)
        with self._lock:
            self._model = model
            self._model_epoch = int(model.epoch)
            self._model_columns = columns
            self._param_write = {}
            self._param_write_gen = {}
            self._block_write = {}
            self._state["model"] = summary
            self._state["model_at"] = self._clock()
            # The line the step asks for, in the log drawer rather than only in
            # Python logging: the drawer is where the user actually looks.
            self._append_log(
                "LOG",
                f"protocol v{summary['proto']} model: {summary['param_count']} "
                f"parameters, layout_fp 0x{summary['layout_fp']:08X}",
                cat="module",
            )
            if missing:
                # Not an error: an unlabelled parameter is still shown by id.
                self._append_log(
                    "WARN",
                    f"нет подписи для {len(missing)} параметров: "
                    + ", ".join(missing[:6])
                    + (" …" if len(missing) > 6 else ""),
                    cat="module",
                )

    def _on_param_ack(self, info: dict) -> None:
        """SET_PARAM progressed: pending, confirmed, or a terminal error.

        ACK OK by itself is not a number. Confirmation arrives as PARAM, as a
        same-value ACK, or as a bounded STATE readback.
        """
        with self._lock:
            pid = info.get("param_id")
            if not pid and info.get("index") is not None and self._model is not None:
                found = next(
                    (p.param_id for p in self._model.params if int(p.index) == int(info["index"])),
                    None,
                )
                pid = found
            if not pid:
                return
            spid = str(pid)
            intent = info.get("intent") or {}
            link = self._state.get("link") or {}
            link_sess = int(link.get("session_id") or 0)
            link_boot = int(link.get("boot_id") or 0)
            if intent.get("session_id") is not None and link_sess:
                if int(intent["session_id"]) != link_sess:
                    return
            if intent.get("boot_id") is not None and link_boot:
                if int(intent["boot_id"]) != link_boot:
                    return
            ack_gen = int(
                info.get("generation")
                or intent.get("generation")
                or 0
            )
            cur = self._param_write.get(spid) or {}
            latest = int(self._param_write_gen.get(spid, 0))
            if ack_gen and max(int(cur.get("generation") or 0), latest) > ack_gen:
                return
            kind = str(info.get("kind") or "")
            reason = str(info.get("reason") or "")
            wire_gen = ack_gen or int(self._param_write_gen.get(spid, 0))
            entry = {
                "status": str(info.get("status") or kind or "rejected"),
                "pending": info.get("pending"),
                "generation": wire_gen,
                "error": "",
                "error_text": "",
            }
            if kind == "confirmed" or (info.get("ok") and kind not in ("pending", "readback")):
                entry["pending"] = None
                entry["status"] = str(info.get("status") or "confirmed")
                if info.get("value") is not None:
                    entry["confirmed"] = float(info["value"])
            elif kind == "readback":
                entry["pending"] = info.get("value")
                entry["error"] = "ambiguous"
                entry["error_text"] = _PARAM_ERROR_TEXT["ambiguous"]
            elif kind == "unconfirmed":
                entry["pending"] = None
                entry["error"] = reason or "unconfirmed"
                entry["error_text"] = _PARAM_ERROR_TEXT.get(entry["error"], entry["error"])
            elif kind == "pending":
                entry["pending"] = info.get("pending", info.get("value"))
                entry["status"] = "pending"
            else:
                entry["pending"] = None
                entry["error"] = reason or kind or "failed"
                entry["error_text"] = _PARAM_ERROR_TEXT.get(entry["error"], entry["error"])
            self._param_write[spid] = entry
            if wire_gen >= int(self._param_write_gen.get(spid, 0)):
                self._param_write_gen[spid] = wire_gen
            if spid.startswith("tone.") and kind in ("confirmed", "readback"):
                self._eq_config_epoch += 1
                self._request_eq_curve_refresh_unlocked()
            if kind == "confirmed" and entry.get("confirmed") is not None:
                if not self._confirm_compression(spid, wire_gen, entry["confirmed"]):
                    self._schedule_param_action_unlocked(spid, float(entry["confirmed"]))
            elif kind not in ("pending", "readback") and entry.get("error"):
                if f"param:{spid}" not in self._action_defer:
                    self._param_action_from.pop(spid, None)
                self._refusal_log_unlocked(
                    f"param:{spid}",
                    f"{self._param_title_unlocked(spid)}: {entry['error_text']}",
                )

    def _on_blocks(self, info: Optional[dict]) -> None:
        with self._lock:
            self._blocks_catalog = None if info is None else dict(info)
            self._block_write = {}

    def _on_block_ack(self, info: dict) -> None:
        with self._lock:
            name = str(info.get("slot_name") or "")
            if not name and info.get("slot") is not None and self._blocks_catalog:
                slot = int(info["slot"])
                for rec in self._blocks_catalog.get("records") or []:
                    raw = rec.get("slot")
                    rec_slot = -1 if raw is None else int(raw)
                    if rec_slot == slot:
                        name = str(rec.get("name") or "")
                        break
            if not name:
                return
            prev_write = dict(self._block_write.get(name) or {})
            kind = str(info.get("kind") or "")
            reason = str(info.get("reason") or "")
            entry = {
                "status": str(info.get("status") or kind or "rejected"),
                "pending": info.get("pending"),
                "error": "",
                "error_text": "",
            }
            if kind == "confirmed" or (info.get("ok") and kind not in ("pending", "readback")):
                entry["pending"] = None
                entry["status"] = str(info.get("status") or "confirmed")
            elif kind == "readback":
                entry["pending"] = info.get("pending", info.get("enabled"))
                entry["error"] = "ambiguous"
                entry["error_text"] = _PARAM_ERROR_TEXT["ambiguous"]
            elif kind == "unconfirmed":
                entry["pending"] = None
                entry["error"] = reason or "unconfirmed"
                entry["error_text"] = _PARAM_ERROR_TEXT.get(entry["error"], entry["error"])
            elif kind == "pending":
                entry["pending"] = info.get("pending", info.get("enabled"))
                entry["status"] = "pending"
            else:
                entry["pending"] = None
                entry["error"] = reason or kind or "failed"
                entry["error_text"] = _PARAM_ERROR_TEXT.get(entry["error"], entry["error"])
            self._block_write[name] = entry
            title = labels.slot_title(name)
            if kind == "confirmed" and info.get("enabled") is not None:
                if entry["status"] != "unchanged":
                    self._defer_action_log_unlocked(
                        f"block:{name}",
                        f"{title}: " + ("включён" if int(info["enabled"]) else "выключен"),
                    )
            elif kind not in ("pending", "readback") and entry["error"]:
                self._refusal_log_unlocked(f"block:{name}", f"{title}: {entry['error_text']}")
            was_pending = str(prev_write.get("status") or "") == "pending"
            if (
                kind == "confirmed"
                and was_pending
                and info.get("enabled") is not None
            ):
                stt = str(entry.get("status") or "")
                if stt in ("confirmed", "unchanged", "clamped"):
                    self._patch_block_catalog_enabled_unlocked(
                        name, int(info["enabled"]),
                    )

    def _on_block(self, ev: dict) -> None:
        with self._lock:
            cat = self._blocks_catalog
            if cat is None:
                return
            layout = int(cat.get("layout_fp") or 0)
            if int(ev.get("layout_fp") or 0) != layout:
                return
            slot = int(ev.get("slot") or 0)
            flags = int(ev.get("flags") or 0)
            enabled = bool(flags & proto_v1.SLOT_FLAG_ENABLED) if "flags" in ev else bool(
                int(ev.get("enabled") or 0)
            )
            records = []
            for rec in cat.get("records") or []:
                raw = rec.get("slot")
                rec_slot = -1 if raw is None else int(raw)
                if rec_slot == slot:
                    records.append({
                        **rec,
                        "flags": flags if "flags" in ev else int(rec.get("flags") or 0),
                        "enabled": enabled,
                        "can_disable": bool(flags & proto_v1.SLOT_FLAG_CAN_DISABLE),
                        "auto_off": bool(flags & proto_v1.SLOT_FLAG_AUTO_OFF),
                        "persisted": bool(flags & proto_v1.SLOT_FLAG_PERSISTED),
                    })
                    name = str(rec.get("name") or "")
                    write = self._block_write.get(name)
                    if write and write.get("status") == "pending":
                        self._block_write[name] = {
                            "status": "confirmed",
                            "pending": None,
                            "error": "",
                            "error_text": "",
                        }
                else:
                    records.append(dict(rec))
            cat = dict(cat)
            cat["records"] = records
            cat["state_revision"] = int(ev.get("state_revision") or cat.get("state_revision") or 0)
            self._blocks_catalog = cat
            model = self._model
            if model is not None and ev.get("state_revision") is not None:
                self._model = replace(
                    model, state_revision=int(ev.get("state_revision") or 0),
                )
            if int(ev.get("origin_session_id") or 0) == 0:
                name = next(
                    (str(r.get("name") or "") for r in records if r.get("slot") == slot), ""
                )
                self._append_log(
                    "LOG",
                    f"Изменено на модуле: {labels.slot_title(name) or f'блок {slot}'}: "
                    + ("включён" if enabled else "выключен"),
                    cat="module",
                )

    def _on_param(self, ev: dict) -> None:
        """Authoritative DSP_PARAM. External origin and our own echo both land here."""
        with self._lock:
            model = self._model
            if model is None:
                return
            if int(ev.get("layout_fp") or 0) != int(model.layout_fp):
                return
            index = int(ev.get("index") or 0)
            if not 0 <= index < len(model.values):
                return
            values = list(model.values)
            values[index] = float(ev["value"])
            param_id = ""
            for param in model.params:
                if int(param.index) == index:
                    param_id = str(param.param_id)
                    break
            if param_id:
                w = self._param_write.get(param_id) or {}
                conf = w.get("confirmed")
                if w.get("status") in ("confirmed", "unchanged") and conf is not None:
                    if abs(float(ev["value"]) - float(conf)) > 1e-6:
                        self._param_write[param_id] = {
                            "status": "live",
                            "pending": None,
                            "generation": w.get("generation"),
                            "error": "",
                            "error_text": "",
                        }
            if param_id.startswith("tone.") and float(model.values[index]) != float(ev["value"]):
                self._eq_config_epoch += 1
                self._request_eq_curve_refresh_unlocked()
            self._model = replace(
                model,
                values=tuple(values),
                state_revision=int(ev.get("state_revision") or 0),
            )
            self._patch_column_value_unlocked(index, float(ev["value"]))
            summary = self._state.get("model")
            if isinstance(summary, dict):
                summary["state_revision"] = int(ev.get("state_revision") or 0)
            origin = int(ev.get("origin_session_id") or 0)
            if origin == 0 and param_id:
                self._queue_module_external_unlocked(
                    param_id, float(ev["value"]), self._clock()
                )

    def _patch_column_value_unlocked(self, index: int, value: float) -> None:
        model = self._model
        columns = self._model_columns
        if model is None or not columns:
            return
        param = next((p for p in model.params if int(p.index) == int(index)), None)
        if param is None:
            return
        text = ui_model.format_value(param, value)
        for col in columns:
            for entry in col.get("params") or []:
                if int(entry.get("index") or -1) == int(index):
                    entry["value"] = float(value)
                    entry["text"] = text

    def _on_volume(self, v: dict) -> None:
        with self._lock:
            self._note_frame()
            reported = volume_dict(
                int(v.get("volume_cdb", 0)),
                int(v.get("mute", 0)),
                int(v.get("balance_db", 0)),
            )

            if self._vol_locked:
                # First DSP_VOLUME after lock unlocks. After BOOTED, any report is
                # the rebooted module's truth (including an in-flight SET_VOLUME
                # the demo may still have applied).
                self._vol_reported = reported
                self._vol_journal = dict(reported)
                self._state["volume"] = dict(v)
                self._vol_locked = False
                self._vol_intent = None
                self._vol_ack_await_echo = False
                return

            # Always remember module truth for failed-ACK recovery.
            self._vol_reported = reported
            self._state["volume"] = dict(v)

            if self._vol_intent is not None:
                # No snap-back while intent is live, unless this is the echo
                # after ACK of the newest intent generation.
                if (
                    self._vol_ack_await_echo
                    and self._vol_ack_gen is not None
                    and self._vol_ack_gen == self._vol_intent_gen
                ):
                    self._vol_intent = None
                    self._vol_ack_await_echo = False
                    self._vol_ack_gen = None
                    self._schedule_volume_action_unlocked(reported)
                # else: keep intent (older echoes / console keys while busy)
                return
            self._vol_journal = dict(reported)

            # No intent and not interacting: follow module (console keys, etc.).

    def _ack_matches_current_intent(self, info: dict) -> bool:
        """True if the ACK/error refers to the newest intent generation."""
        if self._vol_intent is None:
            return False
        gen = info.get("gen")
        if gen is None:
            # Direct unit-test callbacks without gen: treat as current.
            return True
        return int(gen) == int(self._vol_intent_gen)

    def _on_volume_ack(self, info: dict) -> None:
        with self._lock:
            if not self._ack_matches_current_intent(info):
                # Stale ACK of an older generation: keep newer intent.
                return
            if info.get("ok"):
                # Drop intent only after the following DSP_VOLUME.
                self._vol_ack_await_echo = True
                self._vol_ack_gen = int(info["gen"]) if info.get("gen") is not None else self._vol_intent_gen
                return
            # Non-OK ACK or retries exhausted for the newest value.
            self._vol_intent = None
            self._vol_ack_await_echo = False
            self._vol_ack_gen = None
            self._vol_gesture = False
            self._vol_gesture_moved = False

    def _on_meters(self, m: dict) -> None:
        now = self._clock()
        with self._lock:
            self._note_frame()
            self._state["meters"] = m
            self._state["meters_at"] = now
            self._accumulate_peaks_unlocked(m)


    # ---- meters (§19, §19.1, §20) -------------------------------------

    def _on_bypass(self, info: dict) -> None:
        with self._lock:
            self._note_frame()
            out: Dict[str, Any] = {"available": bool(info.get("available"))}
            if out["available"]:
                out["on"] = int(info.get("on", 0))
                out["transitioning"] = int(info.get("transitioning", 0))
                out["state_revision"] = int(info.get("state_revision", 0))
                out["origin_session_id"] = int(info.get("origin_session_id", 0))
            self._state["bypass"] = out

    def _on_bypass_ack(self, info: dict) -> None:
        with self._lock:
            kind = str(info.get("kind") or "")
            entry = {
                "status": str(info.get("status") or kind or "rejected"),
                "pending": info.get("pending"),
                "on": info.get("on"),
                "transitioning": info.get("transitioning"),
                "error": "",
                "error_text": "",
            }
            if kind == "confirmed" or (info.get("ok") and kind not in ("pending", "readback")):
                entry["pending"] = None
            elif kind == "readback":
                entry["error"] = "ambiguous"
                entry["error_text"] = _PARAM_ERROR_TEXT["ambiguous"]
            elif kind == "unconfirmed":
                entry["pending"] = None
                entry["error"] = str(info.get("reason") or "unconfirmed")
                entry["error_text"] = _PARAM_ERROR_TEXT.get(entry["error"], entry["error"])
            elif kind == "pending":
                entry["status"] = "pending"
            else:
                entry["pending"] = None
                entry["error"] = str(info.get("reason") or kind or "failed")
                entry["error_text"] = _PARAM_ERROR_TEXT.get(entry["error"], entry["error"])
            if info.get("state_revision") is not None:
                entry["state_revision"] = int(info["state_revision"])
            if info.get("session_id") is not None:
                entry["session_id"] = int(info["session_id"])
            if info.get("boot_id") is not None:
                entry["boot_id"] = int(info["boot_id"])
            self._bypass_write = entry
            self._state["bypass_write"] = dict(entry)
            if kind in ("confirmed", "readback", "transitioning"):
                self._merge_bypass_from_write_ack_unlocked(entry, info)
            if kind == "confirmed":
                on = int(info.get("on") or entry.get("on") or 0)
                self._defer_action_log_unlocked(
                    "bypass",
                    "Обход DSP: включён" if on else "Обход DSP: выключен",
                )
            elif kind not in ("pending", "readback", "transitioning") and entry["error"]:
                self._refusal_log_unlocked("bypass", f"Обход DSP: {entry['error_text']}")

    def _on_eq_curve(self, snap: Optional[dict]) -> None:
        with self._lock:
            self._note_frame()
            if snap is None:
                self._state["eq_curve"] = None
                self._state["eq_curve_at"] = 0.0
                self._eq_curve_session = None
            else:
                self._state["eq_curve"] = dict(snap)
                at = snap.get("at")
                self._state["eq_curve_at"] = float(self._clock() if at is None else at)
                link = self._state.get("link") or {}
                self._eq_curve_session = (
                    int(link.get("session_id") or 0),
                    int(link.get("boot_id") or 0),
                )
                self._eq_curve_epoch = int(
                    snap.get("config_revision", self._eq_curve_epoch)
                )

    def _on_eq_curve_diag(self, diag: dict) -> None:
        with self._lock:
            self._state["eq_curve_diag"] = dict(diag)

    def _on_meter_list(self, info: dict) -> None:
        """The module declared its meter list: keep the counters, warn on gaps."""
        missing = list(info.get("missing") or [])
        with self._lock:
            self._state["meter_list"] = {
                "count": int(info.get("count") or 0),
                "meters_fp": int(info.get("meters_fp") or 0),
                "missing": missing,
                "card_missing": list(info.get("card_missing", ())),
            }
            if missing:
                # §19.1: a published id the module does not declare leaves its
                # widget blank; that is worth one line, not an error.
                self._append_log(
                    "WARN",
                    f"индикаторов §19.1 не объявлено: {len(missing)} "
                    + ", ".join(missing[:6])
                    + (" …" if len(missing) > 6 else ""),
                    cat="module",
                )

    def _meter_widgets_unlocked(self, meters: dict) -> Optional[dict]:
        """Widget-shaped readings by published id (§19.1), or None without them.

        Everything here comes from BLOCK_METERS; a v0 module sends none of it, so
        the widgets stay blank instead of showing invented numbers.
        """
        block = meters.get("block")
        if not block:
            return None
        quality = self._quality_value_unlocked()
        agc = meters_registry.AgcView.from_readings(block)
        mb = meters_registry.MultibandView.from_readings(block, quality)
        lufs = meters_registry.LufsView.from_readings(block)
        limiter = meters_registry.LimiterView.from_readings(
            block, int(meters.get("clips_total") or 0)
        )
        return {
            "cards": {m.meter_id: block.get(m.meter_id) for m in meters_registry.CARD_METERS},
            **({"adaptive_eq": {m.meter_id: block.get(m.meter_id)
                                for m in meters_registry.ADAPTIVE_METERS}}
               if any(m.meter_id in block for m in meters_registry.ADAPTIVE_METERS) else {}),
            **({"mono": {key: block.get(key) for key in meters_registry.MONO_IDS}}
               if any(key in block for key in meters_registry.MONO_IDS) else {}),
            "agc2": {
                "gain_low_db": agc.gain_low_db,
                "gain_high_db": agc.gain_high_db,
                "gain_s_low_db": agc.gain_s_low_db,
                "gain_s_high_db": agc.gain_s_high_db,
            },
            "multiband": {
                "active_bands": mb.active_bands,
                "bands": [
                    {
                        "in_db": band.in_db,
                        "out_db": band.out_db,
                        "gr_db": band.gr_db,
                        "neutral": band.is_neutral,
                    }
                    for band in mb.bands
                ],
            },
            "limiter": {
                # §19.1: the clip widget counts with clips_total, never safety_clips.
                "gr_db": limiter.gr_db,
                "clips_total": limiter.clips_total,
                "safety_clips_display": limiter.safety_clips_display,
            },
            "lufs": {
                "m": lufs.momentary,
                "s": lufs.short_term,
                "station": lufs.station,
                "station_valid": lufs.station_valid,
            },
        }

    def _quality_value_unlocked(self) -> Optional[str]:
        """The multiband ``quality`` setting, which decides the active band count."""
        model = self._model
        if model is None:
            return None
        for param, value in zip(model.params, model.values):
            if param.param_id == "multiband.quality":
                names = ("eco", "normal", "hq")
                idx = int(round(float(value)))
                if 0 <= idx < len(names):
                    return names[idx]
        return None

    def _on_event(self, ev: dict) -> None:
        need_discard = False
        with self._lock:
            self._note_frame()
            if ev.get("code") == 0x4A:
                self._state.setdefault("device_presets", {})["refresh"] = self._clock()
            if ev.get("code") == 0x41 or ev.get("name") == "FORMAT_CHANGED":
                self._state["format"] = {
                    "rate_hz": ev.get("rate_hz"),
                    "slot_bits": ev.get("slot_bits"),
                }
            if ev.get("code") == 4 or ev.get("name") == "BOOTED":
                self._sound_overload_base = None
                self._sound_clips_base = None
                self._sound_pending = {"overload": 0, "clips": 0}
                self._console_derive.reset()
                # Module rebooted this connection: drop stale UI state, re-PING for fw.
                # Discard pending SET_VOLUME (never replay). Next DSP_VOLUME unlocks
                # with whatever the rebooted module reports.
                self._state["firmware"] = ""
                self._state["format"] = None
                self._state["meters"] = None
                self._state["meters_at"] = 0.0
                self._state["bypass"] = None
                self._state["device_presets"] = self._fresh_device_presets()
                self._state["meter_list"] = None
                self._state["link"] = None
                self._state["link_at"] = 0.0
                self._state["load"] = None
                self._state["load_at"] = 0.0
                self._state["load_diag"] = self._fresh_load_diag()
                # BOOTED discards the whole v0.1 model: new numbering, new read.
                self._state["model"] = None
                self._state["model_at"] = 0.0
                self._param_write = {}
                self._param_write_gen = {}
                self._model = None
                self._model_epoch = -1
                self._model_columns = None
                self._peak_acc = None
                self._last_meters_out = None
                self._lock_volume_unlocked()
                need_discard = True
            name = ev.get("name") or "?"
            if name == "FORMAT_CHANGED" or ev.get("code") == 0x41:
                rate = ev.get("rate_hz")
                bits = ev.get("slot_bits")
                log_text = self._format_rate_bits(rate, bits)
                level = "LOG"
            elif name == "BOOTED" or ev.get("code") == 4:
                log_text = "Модуль перезагрузился"
                level = "LOG"
            else:
                log_text = str(name)
                level = "EVENT"
            cat = "sound" if name == "FORMAT_CHANGED" or ev.get("code") == 0x41 else "module"
            self._append_log(level, log_text, ev, cat=cat)
        if need_discard:
            # Transport also discards on BOOTED; redundant discard is safe.
            self._discard_transport_volume()
        if ev.get("code") == 4 or ev.get("name") == "BOOTED":
            if self._transport is not None:
                self._transport.request_ping()

    def _on_log(self, lg: dict) -> None:
        with self._lock:
            self._note_frame()
            self._append_log(
                lg.get("level", "LOG"),
                lg.get("text", ""),
                lg,
                cat=str(lg.get("cat") or "module"),
            )

    def _on_load(self, snap: Optional[dict]) -> None:
        with self._lock:
            if snap is None:
                self._state["load"] = None
                self._state["load_at"] = 0.0
                return
            self._note_frame()
            self._state["load"] = dict(snap)
            at = snap.get("at")
            self._state["load_at"] = float(self._clock() if at is None else at)

    def _on_load_diag(self, diag: dict) -> None:
        with self._lock:
            self._state["load_diag"] = dict(diag)

    def _on_stats(self, st: dict) -> None:
        # Local transport stats — not a module frame; do not refresh last_frame_at.
        with self._lock:
            self._state["stats"] = st

    def _on_error(self, err: dict) -> None:
        with self._lock:
            self._state["errors"] = (self._state.get("errors") or [])[-50:] + [err]
            kind = err.get("kind")
            if kind in ("volume_retries_exhausted",) or (
                kind == "ack" and err.get("msg") == "DSP_SET_VOLUME"
            ):
                # Mirror non-OK volume outcome if on_volume_ack was not wired.
                # Stale errors for an older generation must not drop a newer intent.
                if self._ack_matches_current_intent(err):
                    self._vol_intent = None
                    self._vol_ack_await_echo = False
                    self._vol_ack_gen = None
                    self._vol_gesture = False
                    self._vol_gesture_moved = False
            self._append_log("ERROR", self._error_log_text(err), err, cat="link")

    _ERROR_KIND_TEXT = {
        "ack": "ошибка подтверждения",
        "volume_read": "чтение громкости",
        "bypass_read": "чтение обхода",
        "meter_list": "список индикаторов",
        "volume_retries_exhausted": "громкость: попытки исчерпаны",
        "write_recovery": "восстановление записи",
    }

    def _error_log_text(self, err: dict) -> str:
        kind = str(err.get("kind") or "error")
        human = self._ERROR_KIND_TEXT.get(kind, kind.replace("_", " "))
        detail = err.get("detail") or err.get("msg") or ""
        if detail:
            human = f"{human}: {detail}"
        return f"{human} ({kind})"

    def _log_buffer_for_cat(self, cat: str) -> List[dict]:
        if cat == "console":
            return self._console_logs
        return self._state.setdefault("logs", [])

    def _buffered_log_count_unlocked(self) -> int:
        return len(self._state.get("logs") or []) + len(self._console_logs)

    def _flush_action_defer_unlocked(self, now: float) -> None:
        ready = [k for k, v in self._action_defer.items() if float(v.get("deadline") or 0) <= now]
        for key in ready:
            spec = self._action_defer.pop(key, None)
            if not spec:
                continue
            text = spec.get("text")
            if key.startswith("param:"):
                self._param_action_from.pop(key[6:], None)
            if not text:
                continue
            self._append_log(str(spec.get("level") or "LOG"), text, cat="action")

    def _defer_action_log_unlocked(
        self, key: str, text: str, *, level: str = "LOG", delay_s: float = 0.7
    ) -> None:
        now = self._clock()
        self._action_defer[key] = {
            "deadline": now + delay_s,
            "text": text,
            "level": level,
        }

    def _refusal_log_unlocked(self, key: str, text: str) -> None:
        """One WARN per refusal; a dragged slider must not repeat it every step."""
        now = self._clock()
        last = self._refusal_last.get(key)
        self._refusal_last[key] = (text, now)
        if last is not None and last[0] == text and (now - last[1]) < 2.0:
            return
        self._append_log("WARN", text, cat="action")

    def _param_title_unlocked(self, pid: str) -> str:
        slot = pid.split(".", 1)[0]
        name = labels.display_name(pid)
        if "." not in pid or name == pid:
            return name
        return f"{labels.slot_title(slot)} · {name}"

    def _param_value_text_unlocked(self, pid: str, value: float) -> str:
        param = self._model.by_id().get(pid) if self._model is not None else None
        if param is None:
            return str(value)
        text = ui_model.format_value(param, value)
        unit = labels.unit_for(pid) or str(getattr(param, "unit", "") or "")
        return f"{text} {unit}" if unit else text

    def _mark_compression(self, pid, generation, token):
        n = {"eco": 3, "normal": 4, "hq": 6}.get(self._quality_value_unlocked())
        if not n:
            return
        ids = [f"multiband.thr_{i}_ofs_db" for i in range(1, n+1)]
        if pid not in ids:
            return
        if not self._compression_log or self._compression_log["token"] != token:
            params = self._model.by_id()
            if pid != ids[0] or not all(k in params for k in ids):
                return
            values = {k: self._model.value(params[k].index) for k in ids}
            if any(v is None for v in values.values()):
                return
            self._compression_log = dict(token=token, before=-sum(values.values())/n,
                                         values=values, done=set())
        self._compression_log["pending"] = (pid, generation)

    def _confirm_compression(self, pid, generation, value):
        group = self._compression_log
        if not group or group.get("pending") != (pid, generation):
            return False
        group.pop("pending")
        self._param_action_from.pop(pid, None)
        group["values"][pid] = value
        group["done"].add(pid)
        n = len(group["values"])
        done = len(group["done"])
        key = "compression:" + group["token"]
        if done == n:
            self._action_defer.pop(key, None)
            old, new = round(group["before"], 2), round(-sum(group["values"].values())/n, 2)
            self._append_log("LOG", f"Compression: {old or 0:g} → {new or 0:g} дБ", cat="action")
            self._compression_log = None
        else:
            # One partial result if the sequential write stops before the last band.
            self._defer_action_log_unlocked(key, f"Compression: подтверждено {done}/{n}",
                                            level="WARN", delay_s=6.)
        return True

    def _schedule_param_action_unlocked(self, pid: str, value: float) -> None:
        old = self._param_action_from.get(pid)
        if old is not None and abs(old - value) < 1e-6:
            # Back where the gesture started: nothing changed for the listener.
            self._action_defer.pop(f"param:{pid}", None)
            self._param_action_from.pop(pid, None)
            return
        text = self._format_param_action_unlocked(pid, value, old)
        self._defer_action_log_unlocked(f"param:{pid}", text)

    def _format_param_action_unlocked(
        self, pid: str, value: float, old: Optional[float] = None
    ) -> str:
        val_text = self._param_value_text_unlocked(pid, value)
        if old is not None:
            val_text = f"{self._param_value_text_unlocked(pid, old)} → {val_text}"
        return f"{self._param_title_unlocked(pid)}: {val_text}, подтверждено"

    def _schedule_volume_action_unlocked(self, reported: Dict[str, int]) -> None:
        """Log only the fields that differ from the last known module volume."""
        prev = self._vol_journal
        self._vol_journal = dict(reported)
        if prev is None or prev["mute"] != reported["mute"]:
            if prev is not None or reported["mute"]:
                self._defer_action_log_unlocked(
                    "volume:mute",
                    "Звук выключен" if reported["mute"] else "Звук включён",
                )
        if prev is None or prev["volume_cdb"] != reported["volume_cdb"]:
            vol = format_volume_readout(reported["volume_cdb"], locked=False)
            self._defer_action_log_unlocked("volume:level", f"Громкость: {vol}")
        if prev is not None and prev["balance_db"] != reported["balance_db"]:
            self._defer_action_log_unlocked(
                "volume:balance", f"Баланс: {reported['balance_db']:+d} dB"
                if reported["balance_db"] else "Баланс: центр",
            )

    def _update_link_journal_unlocked(self, link: str, st: dict) -> None:
        prev = self._link_journal_status
        if link == prev:
            return
        self._link_journal_status = link
        if link == "online":
            if not self._module_replied_logged:
                self._append_log("LOG", "Модуль ответил", cat="link")
                self._module_replied_logged = True
            elif prev == "no_reply":
                self._append_log("LOG", "Связь восстановлена", cat="link")
        elif link == "no_reply":
            self._append_log(
                "WARN",
                "Связь потеряна: модуль не отвечает"
                if self._module_replied_logged else "Модуль не отвечает",
                cat="link",
            )

    def _note_sound_counters_unlocked(self, now: float) -> None:
        load = self._state.get("load") or {}
        meters = self._state.get("meters") or {}
        overload = load.get("overload_count") if isinstance(load, dict) else None
        clips = meters.get("clips_total") if isinstance(meters, dict) else None
        if overload is not None:
            self._accumulate_sound_counter_unlocked(
                "overload", int(overload), now, "Перегрузки DSP"
            )
        if clips is not None:
            self._accumulate_sound_counter_unlocked(
                "clips", int(clips), now, "Срабатывания защиты"
            )

    def _accumulate_sound_counter_unlocked(
        self, key: str, cur: int, now: float, title: str
    ) -> None:
        base_attr = f"_sound_{key}_base"
        base = getattr(self, base_attr, None)
        if base is None:
            setattr(self, base_attr, cur)
            return
        if cur < int(base):
            setattr(self, base_attr, cur)
            return
        # No early return on delta 0: growth held back by the limit below must
        # still be reported once the counter stops.
        delta = cur - int(base)
        self._sound_pending[key] = int(self._sound_pending.get(key, 0)) + delta
        setattr(self, base_attr, cur)
        last = float(self._sound_last_emit.get(key) or 0.0)
        if last > 0.0 and (now - last) < 2.0:
            return
        pending = int(self._sound_pending.get(key) or 0)
        if pending <= 0:
            return
        self._sound_pending[key] = 0
        self._sound_last_emit[key] = now
        self._append_log(
            "LOG",
            f"{title}: +{pending} (всего {cur})",
            cat="sound",
        )

    def _queue_module_external_unlocked(self, pid: str, value: float, now: float) -> None:
        if not self._module_ext_pending:
            self._module_ext_window_at = now
        # Last value per parameter: one second of changes becomes one batch.
        self._module_ext_pending[pid] = value

    def _flush_module_external_batch_unlocked(self, now: float) -> None:
        batch = self._module_ext_pending
        if not batch or (now - self._module_ext_window_at) < 1.0:
            return
        self._module_ext_pending = {}
        if len(batch) > 5:
            self._append_log(
                "LOG", f"Модуль изменил параметры: {len(batch)}", cat="module"
            )
            return
        for pid, value in batch.items():
            self._append_log(
                "LOG",
                f"Изменено на модуле: {self._param_title_unlocked(pid)}: "
                f"{self._param_value_text_unlocked(pid, value)}",
                cat="module",
            )

    def _format_rate_bits(self, rate: Any, bits: Any) -> str:
        try:
            return f"Частота: {cf.format_rate(int(rate))}, {int(bits)} бит"
        except (TypeError, ValueError):
            return f"Частота: {rate}, {bits} бит"

    def _append_log(
        self,
        level: str,
        text: str,
        raw: Any = None,
        src: str = "",
        *,
        cat: str = "action",
        kind: str = "",
    ) -> None:
        self._log_seq += 1
        entry: Dict[str, Any] = {
            "seq": self._log_seq,
            "ts": time.strftime("%H:%M:%S"),
            "level": level,
            "text": text if isinstance(text, str) else json.dumps(text, ensure_ascii=False),
            "raw": raw,
            "cat": cat,
        }
        if src:
            entry["src"] = src
        if kind:
            entry["kind"] = kind
        logs = self._log_buffer_for_cat(cat)
        logs.append(entry)
        overflow = len(logs) - LOG_KEEP
        if overflow > 0:
            self._evict_logs_unlocked(logs, overflow)

    def _append_log_many(self, items: List[tuple]) -> None:
        """Append a whole batch with one trim (console reader feeds batches)."""
        if not items:
            return
        for level, text, raw, src in items:
            self._append_log(level, text, raw, src, cat="console")

    def _evict_logs_unlocked(self, logs: List[dict], count: int) -> None:
        """Drop the oldest ``count`` entries; count unfetched seq as missed."""
        n = min(int(count), len(logs))
        if n <= 0:
            return
        for entry in logs[:n]:
            if int(entry.get("seq") or 0) > self._log_served_seq:
                self._log_missed += 1
        del logs[:n]
        self._log_dropped += n
