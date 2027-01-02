"""Serial transport for SB16 (COM native USB + optional read-only COM6 log)."""

from __future__ import annotations

from dataclasses import dataclass
import hashlib
import logging
import socket
import threading
import struct
import time
from typing import Callable, List, Optional, Protocol

import serial
from serial.tools import list_ports

import codec
import line_control
import connection_session as conn
import block_read
import block_write
import bypass_write
import eq_curve_poll as eqp
import load_poll as lp
import param_write
import meters as meters_registry
import model_session as ms
import presets as device_presets
import preset_rc5 as rc5
import proto_v1

log = logging.getLogger(__name__)

ESP32S3_VID = 0x303A
ESP32S3_PID = 0x1001

ACK_TIMEOUT_S = 0.20
ACK_MAX_RETRIES = 3
REOPEN_INTERVAL_S = 0.50
SUBSCRIBE_BACKOFF_CAP_S = 1.00
METERS_WATCHDOG_S = 2.00
VOLUME_MIN_INTERVAL_S = 1.0 / 25.0  # at most 25 SET_VOLUME frames/s
# §19: one paged METER_DESC read per session; a page is one short frame.
METER_LIST_TIMEOUT_S = 0.50
METER_LIST_RETRIES = 3
PRESET_OP_TIMEOUT_S = 0.50
PRESET_OP_RETRIES = 3
PRESET_APPLY_EVENT_TIMEOUT_S = 5.0
DEVICE_READ_TIMEOUT_S = ACK_TIMEOUT_S
DEVICE_READ_RETRIES = ACK_MAX_RETRIES


class SerialLike(Protocol):
    def read(self, size: int = 1) -> bytes: ...
    def write(self, data: bytes) -> int: ...
    def flush(self) -> None: ...
    def close(self) -> None: ...


def list_serial_ports() -> List[dict]:
    """Return available COM ports, marking ESP32-S3 native USB-JTAG."""
    out = []
    for p in list_ports.comports():
        is_s3 = (p.vid == ESP32S3_VID and p.pid == ESP32S3_PID)
        out.append({
            "device": p.device,
            "description": p.description or "",
            "vid": p.vid,
            "pid": p.pid,
            "is_esp32s3": is_s3,
        })
    out.sort(key=lambda x: (not x["is_esp32s3"], x["device"]))
    return out


def find_esp32s3_port() -> Optional[str]:
    for p in list_serial_ports():
        if p["is_esp32s3"]:
            return p["device"]
    return None


@dataclass
class TransportCallbacks:
    on_connection: Callable[[bool, str], None]
    on_pong: Callable[[dict], None]
    on_volume: Callable[[dict], None]
    on_meters: Callable[[dict], None]
    on_event: Callable[[dict], None]
    on_log: Callable[[dict], None]
    on_stats: Callable[[dict], None]
    on_error: Callable[[dict], None]
    # DSP_SET_VOLUME ACK outcome: {"ok": bool, "volume": (cdb, mute, bal), "result"?: int}
    on_volume_ack: Optional[Callable[[dict], None]] = None
    # Complete v0.1 model read (CAPS -> DESC -> STATE). None = nobody cares.
    on_model: Optional[Callable[[object], None]] = None
    # DFE v1.0 handshake result (§1.1). When set, the transport runs the
    # connection session before the model read; when None, nothing changes.
    on_link: Optional[Callable[[object], None]] = None
    # §19: the meter list arrived (count, meters_fp, missing published ids).
    on_meter_list: Optional[Callable[[dict], None]] = None
    # §16 bypass truth after a read or a device push (JSON-safe dict).
    on_bypass: Optional[Callable[[dict], None]] = None
    # §26 device-side presets: list / preview / apply outcomes (JSON-safe).
    on_device_presets: Optional[Callable[[dict], None]] = None
    # §10.1 DSP_PARAM: the module's value, from this host or from anywhere else.
    on_param: Optional[Callable[[dict], None]] = None
    # SET_PARAM ACK, or a local reject (timeout / layout). ``ok`` is False on reject.
    on_param_ack: Optional[Callable[[dict], None]] = None
    # §7 BLOCK_DESC catalog and §11 BLOCK_EVENT / SET_BLOCK progress.
    on_blocks: Optional[Callable[[Optional[dict]], None]] = None
    on_block: Optional[Callable[[dict], None]] = None
    on_block_ack: Optional[Callable[[dict], None]] = None
    # §21 DSP CPU LOAD snapshot (JSON-safe); ``None`` clears the bridge copy.
    on_load: Optional[Callable[[Optional[dict]], None]] = None
    # Poll counters / gate (JSON-safe dict from :class:`load_poll.LoadDiagnostics`).
    on_load_diag: Optional[Callable[[dict], None]] = None
    # §22 device EQ curve (JSON-safe dict); ``None`` clears the bridge copy.
    on_eq_curve: Optional[Callable[[Optional[dict]], None]] = None
    on_eq_curve_diag: Optional[Callable[[dict], None]] = None
    # Bridge EQ config generation stamped on each GET_EQ_CURVE reply.
    eq_config_revision: Optional[Callable[[], int]] = None
    # §16 bypass write progress (JSON-safe dict).
    on_bypass_ack: Optional[Callable[[dict], None]] = None


class PultTransport:
    """Single-thread serial owner with ACK retries, last-value-wins volume, and reconnect.

    Only the serial thread writes to the port. Callers queue volume/subscription
    intents; an injectable clock and serial_factory support unit tests.
    """

    def __init__(
        self,
        callbacks: TransportCallbacks,
        clock: Optional[Callable[[], float]] = None,
        serial_factory: Optional[Callable[..., SerialLike]] = None,
        find_port: Optional[Callable[[], Optional[str]]] = None,
        requested_session_role: int = proto_v1.ROLE_CONTROLLER,
    ) -> None:
        self._cb = callbacks
        self.line = line_control.LineControl()
        self._clock = clock or time.monotonic
        self._serial_factory = serial_factory or self._default_serial_factory
        self._find_port = find_port or find_esp32s3_port

        self._lock = threading.Lock()
        self._stop = threading.Event()
        self._thread: Optional[threading.Thread] = None

        # User preference (None = auto rediscover 303A:1001) vs currently opened device.
        self._port_pref: Optional[str] = None
        self._opened_port: Optional[str] = None
        self._ser: Optional[SerialLike] = None
        self._dec = codec.SlipDecoder()
        self._scope_lock = threading.Lock()
        self._spectrum_ticket = None
        self._spectrum_next = 0.
        self._scope_ticket = None
        self._scope_next = 0.
        self._seq = 0
        self._tx_dropped = 0
        self._connected = False
        self._need_reconnect = False

        # Desired subscription (re-applied after reconnect / BOOTED).
        # §18/§19.1: block meters carry AGC2, multiband, limiter and LUFS, so
        # they are wanted by default. Until the module declares its meter list the
        # bit is dropped again (_subscribe_payload), so a v0 module sees exactly
        # the levels subscription it always did.
        self._sub_mask = codec.STREAM_LEVELS | proto_v1.STREAM_BLOCK_METERS
        self._sub_hz = 20
        self._sub_waiting_ack = False
        self._sub_seq = 0
        self._sub_ack_since = 0.0
        self._sub_acked = False
        self._sub_acked_at = 0.0
        self._sub_confirmed = False
        self._sub_tries = 0
        self._sub_next_at = 0.0
        self._last_meters_at = 0.0
        # One-shot TX of current mask/hz from the serial thread (incl. unsubscribe 0,0).
        self._sub_send_once = False
        self._ping_requested = False

        # §19/§19.1: the meter list and the id resolution it enables. The book is
        # filled by one paged METER_DESC read per session, and BLOCK_METERS readings
        # are named through it.
        self._meter_book = meters_registry.MeterBook()
        self._meter_reader = meters_registry.MeterListReader(self._on_meter_list)
        self._meter_list_started = False
        self._meter_read_wanted = False
        self._meter_read_deadline = 0.0
        self._meter_read_attempts = 0
        self._meter_read_pages = 0
        self._meter_read_seq: Optional[int] = None

        # §6.1 / §16 / §17: caps decision and device-state reads on a v1 link.
        self._dsp_caps: Optional[codec.Caps] = None
        self._device_state_armed = False
        self._device_state_done = True
        self._device_read_queue: List[str] = []
        self._device_read_active = False
        self._device_read_kind: Optional[str] = None
        self._device_read_seq: Optional[int] = None
        self._device_read_deadline = 0.0
        self._device_read_attempts = 0
        self._bypass_unavailable_sent = False

        # §26: one user preset operation at a time (list, read, apply).
        self._preset_list_reader = device_presets.PresetListReader(
            self._on_preset_list_done
        )
        self._preset_content_reader: Optional[device_presets.PresetContentReader] = None
        # Slots the list reports without data: one GET_PRESET tells a damaged
        # slot (FAILED) from an empty one (NOT_FOUND). Kept until the link resets
        # or the slot changes, so a list refresh does not ask again.
        self._preset_slot_states: dict = {}
        self._preset_probe_queue: list = []
        self._preset_probe_event: dict = {}
        self._upload = device_presets.PresetTransfer(
            self._send_upload, clock=self._clock, on_done=self._upload_done,
            on_error=self._upload_error)
        self._upload_phase = None
        self._preset_job: Optional[str] = None
        self._preset_read_seq: Optional[int] = None
        self._preset_deadline = 0.0
        self._preset_attempts = 0
        self._preset_pages = 0
        self._preset_apply_id: Optional[bytes] = None
        self._preset_apply_ack = False
        self._preset_apply_saw_event = False
        self._preset_apply_saw_resync = False
        self._preset_apply_deadline = 0.0

        # Last-value-wins pending volume (never auto-sent by transport).
        # ``gen`` is a bridge intent generation; ACK callbacks echo it so a
        # stale ACK cannot drop a newer intent (A→B→A safe).
        self._pending_vol: Optional[tuple] = None
        self._pending_gen: int = 0
        self._vol_waiting_ack = False
        self._vol_seq = 0
        self._vol_sent_at = 0.0
        self._vol_attempts = 0
        self._vol_inflight: Optional[tuple] = None
        self._vol_inflight_gen: int = 0
        self._vol_last_tx_at = 0.0
        # Bumped on discard so a TX that already took pending cannot re-arm.
        self._vol_epoch: int = 0

        self._last_stats_at = 0.0

        # v0.1 model read (read-only; never sends SET_PARAM). Created lazily in
        # the serial thread so ``send`` is always that thread's own write.
        self._model: Optional[ms.ModelSession] = None
        self._model_enabled = callbacks.on_model is not None

        # DFE v1.0 handshake (§1.1). Opt-in: with ``on_link`` unset the transport
        # behaves exactly as before, so an existing caller cannot be surprised by
        # four extra requests on a module that does not answer them.
        self._conn: Optional[conn.ConnectionSession] = None
        self._conn_enabled = getattr(callbacks, "on_link", None) is not None
        #: Set once the handshake has given up, so the fallback runs exactly once
        #: and a module that is not DFE v1.0 still gets the v0/v0.1 read.
        self._conn_fell_back = False

        # Readiness of this connection (serial thread writes, others only read).
        # With the handshake enabled the module is spoken to in the order of §1.1:
        # nothing but the handshake itself goes out until the link is agreed, and
        # SUBSCRIBE / SET_VOLUME wait for the model read as well. Both flags drop
        # on open, close and BOOTED, so a new epoch always starts from PING.
        self._link_ready = False
        self._refresh_preset_blocks = False
        self._model_ready = False
        self._can_write = True
        self._granted_role = proto_v1.ROLE_CONTROLLER
        self._requested_session_role = int(requested_session_role)

        # §21: ~2 Hz GET_LOAD on a validated v1 link with CAPS bit 10.
        self._load_snapshot: Optional[dict] = None
        self._load_poller = lp.LoadPoller(
            self._send_get_load,
            self._publish_load_snapshot,
            self._publish_load_diag,
        )

        # §10: gestures queued by the UI thread, sent only by the serial thread.
        self._param_queue: List[tuple] = []
        self._params = param_write.ParamCoalescer(
            self._send_set_param,
            self._retransmit_set_param,
            self._on_param_status,
            self._admit_param,
        )
        self._link: Optional[object] = None
        # Last SET_PARAM actually written: (seq, payload). Retries resend this pair.
        self._param_tx: Optional[tuple] = None
        self._param_read_index: Optional[int] = None
        self._param_read_seq: Optional[int] = None
        self._param_read_at = 0.0
        self._param_read_tries = 0

        self._block_queue: List[dict] = []
        self._blocks = block_write.BlockCoalescer(
            self._send_set_block,
            self._retransmit_set_block,
            self._on_block_status,
            self._admit_block,
        )
        self._block_tx: Optional[tuple] = None
        self._block_catalog: Optional[block_read.BlockCatalog] = None
        self._block_reader = block_read.BlockDescSession(self._send_get_block_desc)
        self._block_read_deadline = 0.0
        self._block_read_attempts = 0
        self._block_read_slot: Optional[int] = None
        self._block_read_seq: Optional[int] = None
        self._block_read_at = 0.0
        self._block_read_tries = 0

        #: After an exhausted param/block readback, re-read STATE (and BLOCK_DESC)
        #: before any new SET_PARAM / SET_BLOCK leaves the host.
        self._write_recovery = False
        self._write_recovery_need_state = False
        self._write_recovery_need_blocks = False
        self._write_recovery_need_bypass = False
        self._write_recovery_failed = False
        self._write_recovery_error = ""
        self._recovery_seq = 0
        self._block_catalog_seq = 0

        self._eq_curve = eqp.EqCurveFetcher(
            self._send_get_eq_curve,
            self._publish_eq_snapshot,
            self._publish_eq_diag,
            config_revision=self._eq_config_revision,
        )

        self._bypass_queue: List[dict] = []
        self._bypass = bypass_write.BypassCoalescer(
            self._send_set_bypass,
            self._retransmit_set_bypass,
            self._on_bypass_status,
            self._admit_bypass,
        )
        self._bypass_tx: Optional[tuple] = None
        self._bypass_read_wanted = False
        self._bypass_read_seq: Optional[int] = None
        self._bypass_read_payload: bytes = b""
        self._bypass_read_at = 0.0
        self._bypass_read_tries = 0
        # False until a fresh BYPASS_STATE. STATE and BLOCK_DESC do not set it.
        self._bypass_state_valid = False
        self._bypass_rev: Optional[int] = None

    @staticmethod
    def _default_serial_factory(port: str) -> serial.Serial:
        ser = serial.Serial()
        ser.port = port
        ser.baudrate = 115200
        ser.timeout = 0.02
        ser.write_timeout = 0.10
        # Never assert DTR/RTS: ESP32-S3 resets on USB_UART_CHIP_RESET otherwise (D-094)
        ser.dtr = False
        ser.rts = False
        ser.open()
        return ser

    def start(self, port: Optional[str] = None) -> None:
        self.stop()
        # None means auto mode: rediscover 303A:1001 on every reopen.
        self._port_pref = port
        self._opened_port = None
        self._stop.clear()
        self._thread = threading.Thread(target=self._run, name="pult-serial", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        if self._thread is not None:
            self._thread.join(timeout=2.0)
            self._thread = None
        # Port close belongs to the serial thread; if it already exited, mop up.
        if self._ser is not None:
            self._close_port(notify=True)

    def set_volume(
        self, volume_cdb: int, mute: int, balance_db: int, gen: int = 0
    ) -> None:
        with self._lock:
            self._pending_vol = (int(volume_cdb), 1 if mute else 0, int(balance_db))
            self._pending_gen = int(gen)

    def discard_volume(self) -> None:
        """Drop pending / in-flight volume (lock events: disconnect, BOOTED, no-reply)."""
        self._discard_volume()

    def queue_set_param(self, index, value=None, layout_fp=None, **extra) -> None:
        """Remember one parameter gesture. The serial thread coalesces and sends it.

        A dict already carrying epoch / session / boot is stored as given, so a
        gesture from an older model is still rejected when the layout happens
        to match. A bare ``(index, value, layout_fp)`` is stamped when it is sent.
        """
        if isinstance(index, dict):
            intent = dict(index)
        else:
            intent = {
                "index": int(index),
                "value": float(value),
                "layout_fp": int(layout_fp) & 0xFFFFFFFF,
            }
            intent.update(extra)
        with self._lock:
            self._param_queue.append(intent)

    def drop_param_writes(self) -> None:
        """Forget every gesture. Used on disconnect, boot and STATE_RESYNC."""
        with self._lock:
            self._param_queue.clear()
        self._params.reset()
        self._param_tx = None
        self._clear_param_readback()

    def queue_set_block(self, intent: dict) -> None:
        with self._lock:
            self._block_queue.append(dict(intent))

    def queue_set_bypass(self, intent: dict) -> None:
        with self._lock:
            # One ingress slot: a newer click replaces the previous, it does not pile up.
            self._bypass_queue = [dict(intent)]

    def drop_bypass_writes(self) -> None:
        with self._lock:
            self._bypass_queue.clear()
        self._bypass.reset()
        self._bypass_tx = None
        self._bypass_read_wanted = False
        self._bypass_read_seq = None
        self._bypass_read_payload = b""

    def drop_block_writes(self) -> None:
        with self._lock:
            self._block_queue.clear()
        self._blocks.reset()
        self._block_tx = None
        self._clear_block_readback()

    def set_subscription(self, mask: int, hz: int) -> None:
        with self._lock:
            self._sub_mask = mask & 0xFFFF
            self._sub_hz = max(0, min(30, int(hz)))
            self._reset_subscription_state_unlocked()
            self._sub_next_at = 0.0
            # Serial thread must emit the new desire once (including DSP_SUBSCRIBE(0,0)).
            self._sub_send_once = True

    def request_ping(self) -> None:
        """Ask the serial thread to send MSG_PING (e.g. after EVENT BOOTED)."""
        with self._lock:
            self._ping_requested = True

    def request_device_preset_list(self) -> bool:
        """Queue a §26 preset list read (serial thread). One op at a time."""
        with self._lock:
            if self._preset_job is not None:
                return False
            if not self._preset_storage_advertised():
                return False
            self._preset_metadata = {}
            self._preset_job = "list"
            return True

    def request_device_preset_read(self, preset_id: bytes) -> bool:
        with self._lock:
            if self._preset_job is not None:
                return False
            if not self._preset_storage_advertised():
                return False
            self._preset_job = "read"
            self._preset_apply_id = bytes(preset_id)
            return True

    def request_preset_upload(self, preset_id, name, content):
        with self._lock:
            meta = getattr(self, "_preset_metadata", {})
            if (self._preset_job is not None or not self._preset_op_ready()
                    or not self._can_write or (not getattr(self._link, "implicit_session", False)
                    and self._granted_role < proto_v1.ROLE_ADMIN)
                    or meta.get("pending_flags", 0) & 1
                    or not any(r["id"] == preset_id.hex() for r in meta.get("slots", []))
                    or not 0 < len(content) <= meta.get("max_size", 0)):
                return False
            self._upload.start(self._clock(), preset_id, name, content)
            self._preset_job = "upload"
            return True

    def _send_upload(self, kind, payload, want_ack, seq):
        return self._send_frame(kind, payload, codec.FLAG_WANT_ACK if want_ack else 0, seq=seq)

    def _upload_done(self, stored):
        self._preset_slot_states.pop(stored.preset_id.hex(), None)
        self._clear_preset_job()
        self._safe_cb("on_device_presets", {"kind": "upload_done", "id": stored.preset_id.hex()})

    def _upload_error(self, detail):
        self._clear_preset_job()
        self._safe_cb("on_device_presets", {"kind": "upload_error", "detail": detail})

    def request_preset_store(self, op, pid, token, name, now):
        with self._lock:
            if (self._preset_job is not None or not self._preset_storage_advertised()
                    or not self._can_write or (not getattr(self._link, "implicit_session", False)
                    and self._granted_role < proto_v1.ROLE_ADMIN)):
                return False
            self._store_frame = rc5.command(self._dsp_caps.feature_bits, op, pid, token, name, now)
            self._store_token = token.hex()
            self._store_retry = 0
            self._store_after = 0
            self._preset_job = "store"
            return True

    def request_device_preset_apply(self, preset_id: bytes) -> bool:
        with self._lock:
            if self._preset_job is not None:
                return False
            if not self._can_write or (not getattr(self._link, "implicit_session", False)
                                       and self._granted_role < proto_v1.ROLE_ADMIN):
                return False
            if not self._preset_storage_advertised():
                return False
            self._preset_job = "apply"
            self._preset_apply_id = bytes(preset_id)
            return True

    def _resolve_target_port(self) -> Optional[str]:
        if self._port_pref is not None:
            return self._port_pref
        return self._find_port()

    def _open_port(self) -> bool:
        target = self._resolve_target_port()
        if not target:
            return False
        try:
            ser = self._serial_factory(port=target)
            self._ser = ser
            self._opened_port = target
            self._dec.reset_partial()
            self._connected = True
            self._need_reconnect = False
            self._discard_volume()
            self._reset_subscription_state()
            self._reset_readiness()
            if self._conn_enabled:
                self._device_state_done = False
                # The meter list is read after the link and the model exist (§19),
                # never before the handshake has said what the module is.
                self._start_connection_session()
            else:
                self._start_model_session()
                self._start_meter_list_read()
            self._safe_cb("on_connection", True, target)
            return True
        except (serial.SerialException, OSError, TypeError, ValueError):
            return False

    def _close_port(self, notify: bool = True) -> None:
        if self._ser is not None:
            try:
                self._ser.close()
            except Exception:
                pass
            self._ser = None
        was = self._connected
        self._connected = False
        self._opened_port = None
        self._discard_volume()
        self.drop_param_writes()
        self._reset_subscription_state()
        self._reset_readiness()
        self._stop_meter_list_read()
        self._reset_device_state()
        self._reset_preset_ops()
        self._stop_model_session()
        if notify and was:
            self._safe_cb("on_connection", False, self._port_pref or "")

    # ---- §21 LOAD poll (serial thread only) --------------------------------

    def _send_get_load(self) -> Optional[int]:
        return self._send_frame(
            proto_v1.MSG_GET_LOAD, proto_v1.encode_get_load(), 0,
        )

    def _publish_load_snapshot(self, snap: Optional[dict]) -> None:
        if snap is None:
            self._load_snapshot = None
            self._safe_cb("on_load", None)
            return
        self._load_snapshot = dict(snap)
        self._safe_cb("on_load", self._load_snapshot)

    def _publish_load_diag(self, diag: lp.LoadDiagnostics) -> None:
        self._safe_cb("on_load_diag", diag.as_dict())

    def _reset_load_poll(self) -> None:
        self._load_snapshot = None
        self._load_poller.reset()
        self._safe_cb("on_load", None)
        self._publish_load_diag(self._load_poller.diagnostics())

    def _eq_config_revision(self) -> int:
        fn = getattr(self._cb, "eq_config_revision", None)
        if fn is None:
            return 0
        try:
            return int(fn())
        except (TypeError, ValueError):
            return 0

    def _reset_eq_curve(self) -> None:
        self._eq_curve.reset()
        self._safe_cb("on_eq_curve", None)
        self._publish_eq_diag(self._eq_curve.diagnostics())

    # DSP_for_ESP docs/SPECTRUM_PROTOCOL.md, D-204. No ACK or retry.
    def spectrum_available(self):
        caps = self._dsp_caps
        return bool(self._connected and self._link_ready and self._traffic_ready()
                    and caps is not None and caps.has(1 << 30))

    def spectrum_frame(self, visible):
        with self._scope_lock:
            now = self._clock()
            if (not self.spectrum_available() or self._spectrum_ticket
                    or now < self._spectrum_next or not visible()):
                return None
            ticket = dict(ready=threading.Event(), created=now, seq=None,
                          visible=visible, data=None)
            self._spectrum_ticket = ticket
        ticket["ready"].wait(.56)
        return ticket["data"]

    def _finish_spectrum(self, data=None):
        ticket, self._spectrum_ticket = self._spectrum_ticket, None
        if ticket:
            ticket["data"] = data
            ticket["ready"].set()

    def _pictures_full(self, now):
        # Both pictures share the two wire slots. Expire before scheduling
        # anything, otherwise two lost replies could stall controls forever.
        with self._scope_lock:
            for t, finish in ((self._scope_ticket, self._finish_scope),
                              (self._spectrum_ticket, self._finish_spectrum)):
                if t and t["seq"] is not None and now >= t["deadline"]:
                    finish()
            return self._picture_count() >= min(2, self._max_inflight())

    def _picture_count(self):
        return sum(t is not None and t["seq"] is not None
                   for t in (self._scope_ticket, self._spectrum_ticket))

    def _tick_spectrum(self, now):
        with self._scope_lock:
            t = self._spectrum_ticket
            if not t:
                return
            if not self.spectrum_available():
                self._finish_spectrum()
                return
            if t["seq"] is not None:
                if now >= t["deadline"]:
                    self._finish_spectrum()
                return
            if (now - t["created"] >= .05 or not t["visible"]()
                    or self._picture_count() >= min(2, self._max_inflight())
                    or self._preset_job is not None or self._meter_read_wanted
                    or self._write_recovery or self._pending_vol is not None
                    or self._param_queue or self._block_queue or self._bypass_queue
                    or self._params.pending or self._blocks.pending or self._bypass.pending
                    or self._outstanding_requests()):
                self._finish_spectrum()
                return
            seq = self._send_frame(0x58, bytes.fromhex("02 02 40 00"), 0)
            if seq is None:
                self._finish_spectrum()
                return
            t.update(seq=seq, deadline=now+.5)
            self._spectrum_next = now+.05

    def _accept_spectrum(self, frame):
        with self._scope_lock:
            t = self._spectrum_ticket
            payload = frame.payload
            if (not t or t["seq"] != frame.seq or not self.spectrum_available()
                    or self._clock() >= t["deadline"] or len(payload) not in (18, 146)):
                return
            _, kind, channel, encoding, flags, rate, total, first, count, size = (
                struct.unpack_from("<HBBBBIHHHH", payload))
            if (kind, channel, encoding, flags, first) != (2, 2, 2, 1, 0):
                return
            if (rate, total, count, size, len(payload)) == (0, 0, 0, 0, 18):
                self._finish_spectrum()
            elif rate in (44100, 48000) and (total, count, size, len(payload)) == (64, 64, 128, 146):
                self._finish_spectrum([x / 100 for x in struct.unpack_from("<64h", payload, 18)])

    def line_available(self):
        caps = self._dsp_caps
        return bool(self._connected and self._link_ready and self._traffic_ready()
                    and caps is not None and caps.has(line_control.CAP))

    def line_view(self):
        return self.line.snapshot(self._clock()) if self.line_available() else None

    def line_ask(self, action, value=None):
        return bool(self.line_available() and self._can_write
                    and self._granted_role >= proto_v1.ROLE_CONTROLLER
                    and self.line.ask(action, value))

    def _tick_line(self, now):
        if not self.line_available():
            return
        idle = (self._preset_job is None and not self._params.has_inflight
                and self._outstanding_requests() + self._picture_count() < self._max_inflight())
        self.line.tick(now, self._send_frame if idle else None,
                       self._can_write and self._granted_role >= proto_v1.ROLE_CONTROLLER)

    def scope_available(self) -> bool:
        caps = self._dsp_caps
        return bool(self._connected and self._link_ready and self._traffic_ready()
                    and caps is not None and caps.has(1 << 25))

    def scope_pair(self):
        """One short-lived UI demand. Only the transport thread touches serial."""
        with self._scope_lock:
            now = self._clock()
            if not self.scope_available() or self._scope_ticket or now < self._scope_next:
                return None
            ticket = dict(ready=threading.Event(), created=now, seq=None, data=None)
            self._scope_ticket = ticket
        ticket["ready"].wait(.5)
        return ticket["data"]

    def _finish_scope(self, data=None):
        # Caller holds _scope_lock. Reset also wakes waiters on disconnect.
        ticket, self._scope_ticket = self._scope_ticket, None
        if ticket:
            ticket["data"] = data
            ticket["ready"].set()

    def _tick_scope(self, now):
        with self._scope_lock:
            ticket = self._scope_ticket
            if ticket is None:
                return
            if not self.scope_available():
                self._finish_scope()
                return
            if ticket["seq"] is not None:
                if now >= ticket["deadline"]:
                    self._finish_scope()
                return
            if (now - ticket["created"] >= 1/15 or self._write_recovery
                    or self._picture_count() >= min(2, self._max_inflight())
                    or self._preset_job is not None
                    or self._pending_vol is not None or self._param_queue or self._block_queue
                    or self._bypass_queue or self._params.pending or self._blocks.pending
                    or self._bypass.pending or self._outstanding_requests()):
                self._finish_scope()
                return
            seq = self._send_frame(0x58, b"\x01\x03\x80\x00", 0)
            if seq is None:
                self._finish_scope()
                return
            ticket.update(seq=seq, deadline=now+.5)
            self._scope_next = now + 1/15

    def _accept_scope(self, frame):
        with self._scope_lock:
            t = self._scope_ticket
            if (not t or t["seq"] != frame.seq or not self.scope_available()
                    or self._clock() >= t["deadline"] or len(frame.payload) != 274):
                return
            _, kind, channel, encoding, flags, rate, total, first, count, size = (
                struct.unpack_from("<HBBBBIHHHH", frame.payload))
            if rate and (kind, channel, encoding, flags, total, first, count, size) == (
                    1, 3, 1, 1, 128, 0, 128, 256):
                self._finish_scope(list(struct.unpack_from("<128h", frame.payload, 18)))

    def _send_get_eq_curve(self, slot: int, n_points: int) -> Optional[int]:
        if self._outstanding_requests() >= self._max_inflight():
            return None
        try:
            payload = proto_v1.encode_get_eq_curve(int(slot), int(n_points))
        except ValueError:
            return None
        return self._send_frame(proto_v1.MSG_GET_EQ_CURVE, payload, 0)

    def _publish_eq_snapshot(self, snap: Optional[dict]) -> None:
        self._safe_cb("on_eq_curve", None if snap is None else dict(snap))

    def _publish_eq_diag(self, diag: eqp.EqCurveDiagnostics) -> None:
        self._safe_cb("on_eq_curve_diag", diag.as_dict())

    def _eq_curve_gate(self) -> tuple:
        if not self._connected:
            return False, "нет порта"
        if not self._link_ready:
            return False, "нет v1 link"
        if not self._traffic_ready():
            return False, "ожидание готовности"
        if self._dsp_caps is None or not self._dsp_caps.has(proto_v1.FEAT_EQ_CURVE):
            return False, "CAPS без EQ_CURVE"
        if self._eq_slot_from_catalog() is None:
            return False, "нет слота EQ"
        return True, ""

    def _eq_slot_from_catalog(self) -> Optional[int]:
        """The EQ block is the descriptor type ``dfe.eq``, including slot 0."""
        cat = self._block_catalog
        if cat is None:
            return None
        for rec in cat.records:
            if str(rec.type_id) == "dfe.eq":
                return int(rec.slot)
        return None

    def _eq_request_slot(self) -> int:
        slot = PultTransport._eq_slot_from_catalog(self)
        if slot is None:
            return -1
        return int(slot)

    def _tick_eq_curve(self, now: float) -> None:
        if getattr(self._cb, "on_eq_curve", None) is None:
            return
        gate_ok, reason = self._eq_curve_gate()
        slot = self._eq_request_slot()
        self._eq_curve.tick(
            now, gate_ok=gate_ok, gate_reason=reason, slot=slot,
        )

    def request_eq_curve_refresh(self) -> None:
        """Mark EQ_CURVE stale from the bridge thread (serial owner applies rate limit)."""
        with self._lock:
            self._eq_curve.mark_dirty()

    def _maybe_dirty_eq_for_param(self, ev: dict) -> None:
        pid = str(ev.get("param_id") or "")
        if not pid.startswith("tone."):
            return
        kind = str(ev.get("kind") or "")
        if kind in ("confirmed", "readback", "unchanged") or (
            ev.get("ok") and kind not in ("pending",)
        ):
            self._eq_curve.mark_dirty()

    def _load_poll_gate(self) -> tuple:
        if not self._connected:
            return False, "нет порта"
        if not self._link_ready:
            return False, "нет v1 link"
        if not self._traffic_ready():
            return False, "ожидание готовности"
        if self._dsp_caps is None or not self._dsp_caps.has(proto_v1.FEAT_LOAD):
            return False, "CAPS без LOAD"
        return True, ""

    def _tick_load_poll(self, now: float) -> None:
        if getattr(self._cb, "on_load", None) is None:
            return
        gate_ok, reason = self._load_poll_gate()
        self._load_poller.tick(now, gate_ok=gate_ok, gate_reason=reason)

    # ---- §10 SET_PARAM (serial thread sends; UI only queues) ---------------

    def _live_model(self):
        model = self._model
        if model is None or model.model is None or model.phase != ms.READY:
            return None
        return model.model

    def _param_context(self) -> Optional[dict]:
        live = self._live_model()
        if live is None:
            return None
        link = self._link
        ids = {}
        values = {}
        for param in live.params:
            ids[int(param.index)] = param.param_id
            value = live.value(param.index)
            if value is not None:
                values[int(param.index)] = float(value)
        return {
            "epoch": int(live.epoch),
            "layout_fp": int(live.layout_fp),
            "session_id": 0 if link is None else int(link.session_id),
            "boot_id": 0 if link is None else int(link.device.boot_id),
            "ids": ids,
            "values": values,
        }

    def _max_inflight(self) -> int:
        link = self._link
        if link is None:
            return 2
        session = getattr(link, "session", None)
        if session is not None:
            return max(1, int(session.max_inflight))
        info = getattr(link, "info", None)
        if info is None:
            return 2
        return max(1, int(info.max_inflight))

    def _outstanding_requests(self) -> int:
        """Unanswered requests other than the SET_PARAM already in flight.

        A retransmission is the same request, so it must not count itself.
        """
        count = int(self.line.flight is not None)
        model = self._model
        if model is not None and model.request_outstanding:
            count += 1
        if self._preset_read_seq is not None or self._upload.waiting:
            count += 1
        if self._meter_read_wanted and self._meter_read_seq is not None:
            count += 1
        if self._device_read_seq is not None:
            count += 1
        if self._sub_waiting_ack:
            count += 1
        if self._vol_waiting_ack:
            count += 1
        if self._param_read_seq is not None:
            count += 1
        if self._block_read_seq is not None:
            count += 1
        if self._load_poller.outstanding:
            count += 1
        if self._eq_curve.outstanding:
            count += 1
        if self._bypass.has_inflight:
            count += 1
        if self._bypass_read_seq is not None:
            count += 1
        return count

    def _admit_param(self, intent: dict) -> Optional[str]:
        """Re-check the contract immediately before a SET_PARAM leaves.

        ``defer`` means "not now". Any other string is terminal: the frame is
        not written. UI checks are not enough; this is the transmission boundary.
        """
        if not self._connected or not self._link_ready:
            return "offline"
        if self._write_recovery and not self._write_recovery_ready():
            return "defer"
        if self._granted_role < proto_v1.ROLE_CONTROLLER or not self._can_write:
            return "unauthorized"
        if (
            self._preset_job is not None
            or self._param_read_index is not None
            or self._block_read_slot is not None
        ):
            return "defer"
        if not self._traffic_ready():
            return "defer"
        live = self._live_model()
        if live is None:
            return "defer"
        if not self._params.has_inflight and self._outstanding_requests() >= self._max_inflight():
            return "defer"
        if int(intent.get("layout_fp") or 0) != int(live.layout_fp):
            return "stale_layout"
        if int(intent.get("epoch") or 0) != int(live.epoch):
            return "stale_epoch"
        link = self._link
        if link is not None:
            if int(intent.get("session_id") or 0) != int(link.session_id):
                return "stale_session"
            if int(intent.get("boot_id") or 0) != int(link.device.boot_id):
                return "stale_boot"
        index = int(intent.get("index") or 0)
        if not 0 <= index < len(live.params):
            return "unknown"
        param = live.params[index]
        pid = str(intent.get("param_id") or "")
        if pid and not pid.startswith("#") and pid != param.param_id:
            return "stale_epoch"
        reason = param_write.rejection(
            param.param_id, int(param.flags),
            role=self._granted_role, can_write=self._can_write,
        )
        if reason:
            return reason
        number = param_write.normalize_value(
            float(intent["value"]),
            type_code=int(param.type),
            low=float(param.min),
            high=float(param.max),
        )
        if number is None:
            return "bad_arg"
        if not self._params.has_inflight:
            intent["value"] = number
        return None

    def _send_set_param(self, intent: dict) -> Optional[int]:
        gate = self._admit_param(intent)
        if gate:
            return None
        live = self._live_model()
        if live is None:
            return None
        payload = proto_v1.encode_set_param_index(
            int(intent["index"]), int(live.layout_fp), float(intent["value"]),
        )
        seq = self._send_frame(
            proto_v1.MSG_SET_PARAM, payload, codec.FLAG_WANT_ACK,
        )
        if seq is None:
            return None
        self._param_tx = (int(seq) & 0xFF, payload)
        return seq

    def _retransmit_set_param(self) -> Optional[str]:
        """Resend the identical SET_PARAM: same seq, same payload (§4.2)."""
        stored = self._param_tx
        if stored is None:
            return "not_sent"
        seq, payload = stored
        sent = self._send_frame(
            proto_v1.MSG_SET_PARAM, payload, codec.FLAG_WANT_ACK, seq=int(seq),
        )
        if sent is None:
            return "not_sent"
        return None

    def _on_param_status(self, ev: dict) -> None:
        kind = str(ev.get("kind") or "")
        if kind == "readback":
            self._param_read_index = None if ev.get("index") is None else int(ev["index"])
            self._param_read_seq = None
            self._param_read_tries = 0
            self._param_read_at = 0.0
            self._maybe_dirty_eq_for_param(ev)
            self._safe_cb("on_param_ack", ev)
            return
        if kind == "stale_layout":
            self._clear_param_readback()
            self._param_tx = None
            with self._lock:
                self._param_queue.clear()
            self._refresh_authoritative_state(self._clock())
            self._eq_curve.mark_dirty()
            self._maybe_dirty_eq_for_param(ev)
            self._safe_cb("on_param_ack", ev)
            return
        self._maybe_dirty_eq_for_param(ev)
        self._safe_cb("on_param_ack", ev)

    def _complete_intent(self, item, context: dict) -> dict:
        if isinstance(item, dict):
            intent = dict(item)
        else:
            index, value, layout_fp = item
            intent = {
                "index": int(index),
                "value": float(value),
                "layout_fp": int(layout_fp) & 0xFFFFFFFF,
            }
        intent.setdefault("layout_fp", int(context["layout_fp"]))
        intent.setdefault("epoch", int(context["epoch"]))
        intent.setdefault("session_id", int(context["session_id"]))
        intent.setdefault("boot_id", int(context["boot_id"]))
        index = int(intent["index"])
        if not intent.get("param_id"):
            intent["param_id"] = context["ids"].get(index, f"#{index}")
        if intent.get("known") is None:
            intent["known"] = context["values"].get(index)
        return intent

    def _reject_queued(self, reason: str) -> None:
        with self._lock:
            queued = self._param_queue
            self._param_queue = []
        self._params.reset()
        self._param_tx = None
        for item in queued:
            if isinstance(item, dict):
                index = item.get("index")
                param_id = item.get("param_id")
                value = item.get("value")
            else:
                index, value, _layout = item
                param_id = None
            self._safe_cb("on_param_ack", {
                "ok": False,
                "kind": "rejected",
                "status": "rejected",
                "index": None if index is None else int(index),
                "param_id": param_id,
                "value": value,
                "pending": None,
                "reason": reason,
                "result": None,
            })

    def _tick_params(self, now: float) -> None:
        self._tick_param_readback(now)
        self._maybe_finish_write_recovery()
        if not self._connected or not self._link_ready:
            if self._param_queue or self._params.pending:
                self.drop_param_writes()
            return
        if self._write_recovery_failed:
            if self._param_queue or self._params.pending:
                self._reject_queued(self._write_recovery_error or "recovery_failed")
            return
        if self._write_recovery and not self._write_recovery_ready():
            return
        if self._granted_role < proto_v1.ROLE_CONTROLLER or not self._can_write:
            if self._param_queue or self._params.pending:
                self._reject_queued("unauthorized")
            return
        context = self._param_context()
        if context is None:
            if self._param_queue or self._params.pending:
                self.drop_param_writes()
            return
        with self._lock:
            queued = self._param_queue
            self._param_queue = []
        for item in queued:
            self._params.offer(self._complete_intent(item, context))
        self._params.tick(now, allow=True, context=context)

    def _tick_param_readback(self, now: float) -> None:
        if self._param_read_index is None:
            return
        if self._live_model() is None:
            return
        if self._param_read_seq is not None and (now - self._param_read_at) < param_write.ACK_TIMEOUT_S:
            return
        if self._param_read_tries >= 3:
            self._abort_param_readback("unconfirmed")
            return
        seq = self._send_frame(
            codec.MSG_DSP_GET_STATE,
            codec.encode_get_state(int(self._param_read_index), 1),
            codec.FLAG_WANT_ACK,
        )
        if seq is None:
            return
        self._param_read_seq = int(seq) & 0xFF
        self._param_read_at = float(now)
        self._param_read_tries += 1

    def _clear_param_readback(self) -> None:
        self._param_read_index = None
        self._param_read_seq = None
        self._param_read_at = 0.0
        self._param_read_tries = 0

    def _abort_param_readback(self, reason: str) -> None:
        """End an uncertain write: drop the queue and tell the bridge."""
        self._params.fail_readback(reason)
        self._param_tx = None
        with self._lock:
            self._param_queue.clear()
        self._clear_param_readback()
        self._arm_write_recovery(self._clock())

    def _arm_write_recovery(self, now: float) -> None:
        """Invalidate write readiness and start a bounded authoritative re-read."""
        self._recovery_seq += 1
        self._write_recovery = True
        self._write_recovery_failed = False
        self._write_recovery_error = ""
        self._write_recovery_need_state = True
        self._write_recovery_need_blocks = self._block_desc_advertised()
        # A catalog from before this pass is not fresh authoritative data.
        self._block_catalog = None
        self._block_catalog_seq = 0
        self._stop_block_desc_read()
        self._refresh_after_uncertain_write(now)

    def _refresh_after_uncertain_write(self, now: float) -> None:
        """Re-read STATE and BLOCK_DESC only; bypass/volume stay valid."""
        self._params.reset()
        self._param_tx = None
        self._clear_param_readback()
        self._clear_block_readback()
        self._block_tx = None
        with self._lock:
            self._param_queue.clear()
            self._block_queue.clear()
        self._blocks.reset()
        if self._model is not None:
            self._model.reset(now, "uncertain write")
            self._model.start(now)

    def _write_recovery_ready(self) -> bool:
        if not self._write_recovery:
            return True
        if self._write_recovery_failed:
            return False
        if self._write_recovery_need_state:
            return False
        if self._write_recovery_need_blocks:
            return False
        if self._write_recovery_need_bypass:
            return False
        return True

    def _fail_write_recovery(self, reason: str) -> None:
        """Exhausted re-read stays write-disabled. Discarded intents are not replayed."""
        if not self._write_recovery or self._write_recovery_failed:
            return
        self._write_recovery_failed = True
        self._write_recovery_error = str(reason)
        self._bypass_read_wanted = False
        self._bypass_read_seq = None
        self._bypass_read_payload = b""
        self._bypass_read_tries = 0
        self._reject_queued(self._write_recovery_error)
        self._reject_queued_blocks(self._write_recovery_error)
        self._reject_queued_bypass(self._write_recovery_error)
        self._safe_cb("on_error", {"kind": "write_recovery", "detail": self._write_recovery_error})

    def _note_failed_state_recovery(self) -> None:
        if not self._write_recovery_need_state or self._write_recovery_failed:
            return
        model = self._model
        if model is None:
            return
        if model.phase in (ms.V0, ms.FAILED):
            self._fail_write_recovery("state_unavailable")

    def _maybe_finish_write_recovery(self) -> None:
        if not self._write_recovery or self._write_recovery_failed:
            return
        self._note_failed_state_recovery()
        if self._write_recovery_failed:
            return
        fresh_blocks = (
            self._write_recovery_need_blocks
            and self._block_catalog is not None
            and self._recovery_seq != 0
            and self._block_catalog_seq == self._recovery_seq
        )
        if fresh_blocks:
            self._write_recovery_need_blocks = False
        self._maybe_arm_recovery_bypass_read()
        if self._write_recovery_ready():
            self._write_recovery = False
            self._write_recovery_error = ""

    def _accept_param_readback(self, payload: bytes) -> None:
        index = self._param_read_index
        if index is None:
            return
        try:
            frame = proto_v1.decode_state(payload)
        except proto_v1.ProtoDecodeError:
            return
        live = self._live_model()
        if live is not None and int(frame.layout_fp) != int(live.layout_fp):
            self._abort_param_readback("stale_layout")
            return
        if not frame.first_index <= int(index) < frame.first_index + frame.count:
            return
        value = float(frame.values[int(index) - frame.first_index])
        origin = 0 if self._link is None else int(self._link.session_id)
        self._clear_param_readback()
        self._params.note_readback(int(index), value, self._clock())
        self._safe_cb("on_param", {
            "index": int(index),
            "value": value,
            "layout_fp": int(frame.layout_fp),
            "state_revision": int(frame.state_revision),
            "origin_session_id": origin,
            "readback": True,
        })

    def _refresh_authoritative_state(self, now: float) -> None:
        """§3.3: drop gestures and re-read STATE, bypass and volume."""
        self._params.reset()
        self._param_tx = None
        self._clear_param_readback()
        self._clear_block_readback()
        self.drop_block_writes()
        with self._lock:
            self._param_queue.clear()
        if self._model is not None and self._model.phase in (ms.READY, ms.V0):
            self._refresh_after_preset_apply(now)

    def _on_state_resync(self, now: float) -> None:
        """A resync means the per-parameter stream is no longer complete."""
        acquiring = False
        if self._model is not None:
            acquiring = self._model.note_resync(now)
        self._params.reset()
        self._param_tx = None
        self._clear_param_readback()
        self._clear_block_readback()
        self.drop_block_writes()
        self.drop_bypass_writes()
        self._reset_eq_curve()
        with self._lock:
            self._param_queue.clear()
            applying = self._preset_job == "apply"
        # Preset apply already re-reads when both of its events have arrived.
        # A pass that was still reading has already been restarted above.
        if acquiring:
            self._refresh_preset_blocks = True
        if applying or acquiring:
            return
        if self._model is not None and self._model.phase in (ms.READY, ms.V0):
            self._refresh_after_preset_apply(now)

    def _on_param_frame(self, payload: bytes) -> None:
        try:
            ev = proto_v1.decode_param(payload)
        except proto_v1.ProtoDecodeError:
            return
        live = self._live_model()
        if live is not None and int(ev.layout_fp) != int(live.layout_fp):
            self.drop_param_writes()
            self._refresh_authoritative_state(self._clock())
            return
        self._params.note_param(int(ev.index), float(ev.value), self._clock())
        param_id = ""
        if live is not None:
            for p in live.params:
                if int(p.index) == int(ev.index):
                    param_id = str(p.param_id)
                    break
        if param_id.startswith("tone."):
            self._eq_curve.mark_dirty()
        self._safe_cb("on_param", {
            "index": int(ev.index),
            "param_id": param_id,
            "value": float(ev.value),
            "layout_fp": int(ev.layout_fp),
            "state_revision": int(ev.state_revision),
            "origin_session_id": int(ev.origin_session_id),
        })

    # ---- §7 / §11 block catalog and SET_BLOCK ----------------------------

    def _send_get_block_desc(self, payload: bytes) -> Optional[int]:
        return self._send_frame(
            proto_v1.MSG_GET_BLOCK_DESC, payload, codec.FLAG_WANT_ACK,
        )

    def _start_block_desc_read(self) -> None:
        if getattr(self._cb, "on_blocks", None) is None:
            return
        if not self._block_desc_advertised():
            return
        live = self._live_model()
        if live is None:
            return
        self._block_catalog = None
        self._block_reader.start(
            layout_fp=int(live.layout_fp),
            slot_count=int(live.caps.slot_count),
        )
        self._block_read_attempts = 0
        self._block_read_deadline = self._clock() + METER_LIST_TIMEOUT_S
        self._block_reader.request()

    def _stop_block_desc_read(self) -> None:
        self._block_reader.stop()
        self._block_catalog = None
        self._block_read_deadline = 0.0
        self._block_read_attempts = 0

    def _emit_block_catalog(self, cat: block_read.BlockCatalog) -> None:
        self._block_catalog = cat
        if self._write_recovery and not self._write_recovery_failed:
            self._block_catalog_seq = self._recovery_seq
        records = [
            {
                "slot": int(rec.slot),
                "flags": int(rec.flags),
                "name": rec.name,
                "type_id": rec.type_id,
                "is_block": bool(rec.is_block),
                "present": bool(rec.is_present),
                "enabled": bool(rec.is_enabled),
                "can_disable": bool(rec.can_disable),
                "persisted": bool(rec.persisted),
                "auto_off": bool(rec.auto_off),
            }
            for rec in cat.records
        ]
        self._maybe_finish_write_recovery()
        self._safe_cb("on_blocks", {
            "layout_fp": int(cat.layout_fp),
            "state_revision": int(cat.state_revision),
            "records": records,
        })
        slot = self._eq_slot_from_catalog()
        if slot is not None:
            self._eq_curve.configure(slot=slot)
            self._eq_curve.mark_dirty()

    def _tick_block_desc(self, now: float) -> None:
        if not self._block_reader.active:
            return
        if self._block_read_deadline and now >= self._block_read_deadline:
            self._block_read_attempts += 1
            if self._block_read_attempts >= METER_LIST_RETRIES:
                recovering = (
                    self._write_recovery
                    and self._write_recovery_need_blocks
                    and not self._write_recovery_failed
                )
                self._stop_block_desc_read()
                self._safe_cb("on_blocks", None)
                if recovering:
                    self._fail_write_recovery("block_desc_unavailable")
                return
            self._block_read_deadline = now + METER_LIST_TIMEOUT_S
            self._block_reader.request()

    def _block_context(self) -> Optional[dict]:
        live = self._live_model()
        cat = self._block_catalog
        if live is None or cat is None:
            return None
        link = self._link
        by_slot = {int(rec.slot): rec for rec in cat.records}
        names = {int(rec.slot): rec.name for rec in cat.records}
        enabled = {int(rec.slot): 1 if rec.is_enabled else 0 for rec in cat.records}
        can_disable = {int(rec.slot): bool(rec.can_disable) for rec in cat.records}
        rev = getattr(live, "state_revision", None)
        if rev is None:
            rev = int(cat.state_revision)
        return {
            "epoch": int(live.epoch),
            "layout_fp": int(live.layout_fp),
            "session_id": 0 if link is None else int(link.session_id),
            "boot_id": 0 if link is None else int(link.device.boot_id),
            "state_revision": int(rev),
            "names": names,
            "enabled": enabled,
            "can_disable": can_disable,
            "by_slot": by_slot,
        }

    def _complete_block_intent(self, item: dict, context: dict) -> dict:
        intent = dict(item)
        slot = int(intent["slot"])
        intent.setdefault("layout_fp", int(context["layout_fp"]))
        intent.setdefault("epoch", int(context["epoch"]))
        intent.setdefault("session_id", int(context["session_id"]))
        intent.setdefault("boot_id", int(context["boot_id"]))
        intent.setdefault("state_revision", int(context["state_revision"]))
        intent.setdefault("slot_name", context["names"].get(slot, ""))
        intent.setdefault(
            "can_disable",
            bool(context["can_disable"].get(slot, True)),
        )
        if intent.get("known") is None:
            intent["known"] = context["enabled"].get(slot)
        return intent

    def _set_block_advertised(self) -> bool:
        return (
            self._dsp_caps is not None
            and self._dsp_caps.has(proto_v1.FEAT_SET_BLOCK)
        )

    def _admit_block(self, intent: dict) -> Optional[str]:
        if not self._connected or not self._link_ready:
            return "offline"
        if not self._traffic_ready():
            return "defer"
        if self._write_recovery and not self._write_recovery_ready():
            return "defer"
        if (
            self._preset_job is not None
            or self._param_read_index is not None
            or self._block_read_slot is not None
        ):
            return "defer"
        if self._granted_role < proto_v1.ROLE_CONTROLLER or not self._can_write:
            return "unauthorized"
        if not self._set_block_advertised():
            return "unsupported"
        if not self._blocks.has_inflight and self._outstanding_requests() >= self._max_inflight():
            return "defer"
        live = self._live_model()
        if live is None:
            return "defer"
        cat = self._block_catalog
        if cat is None:
            return "defer"
        if int(intent.get("layout_fp") or 0) != int(cat.layout_fp):
            return "stale_layout"
        if int(intent.get("layout_fp") or 0) != int(live.layout_fp):
            return "stale_layout"
        if int(intent.get("epoch") or 0) != int(live.epoch):
            return "stale_epoch"
        link = self._link
        if link is not None:
            if int(intent.get("session_id") or 0) != int(link.session_id):
                return "stale_session"
            if int(intent.get("boot_id") or 0) != int(link.device.boot_id):
                return "stale_boot"
        slot = block_write.intent_slot(intent)
        if slot < 0:
            return "unknown"
        rec = next((r for r in cat.records if int(r.slot) == slot), None)
        if rec is None:
            return "unknown"
        intent_name = str(intent.get("slot_name") or "")
        if block_write.intent_enabled(intent) is None:
            return "bad_arg"
        reason = block_write.rejection_for_record(
            rec,
            role=self._granted_role,
            can_write=self._can_write,
            intent_name=intent_name,
        )
        if reason is None and not self._blocks.has_inflight:
            intent["can_disable"] = bool(rec.can_disable)
            intent["slot_name"] = str(rec.name)
        return reason

    def _send_set_block(self, intent: dict) -> Optional[int]:
        gate = self._admit_block(intent)
        if gate:
            return None
        enabled = block_write.intent_enabled(intent)
        if enabled is None:
            return None
        rev = intent.get("state_revision")
        expected: Optional[int] = None
        if (
            self._conn is not None
            and self._conn.link is not None
            and self._conn.link.info.has(proto_v1.PROTO_FEAT_EXPECTED_REVISION)
            and rev is not None
        ):
            expected = int(rev) & 0xFFFFFFFF
        payload = proto_v1.encode_set_block(
            block_write.intent_slot(intent),
            int(enabled),
            int(intent["layout_fp"]),
            expected,
        )
        seq = self._send_frame(proto_v1.MSG_SET_BLOCK, payload, codec.FLAG_WANT_ACK)
        if seq is None:
            return None
        self._block_tx = (int(seq) & 0xFF, payload)
        return seq

    def _retransmit_set_block(self) -> Optional[str]:
        stored = self._block_tx
        if stored is None:
            return "not_sent"
        seq, payload = stored
        sent = self._send_frame(
            proto_v1.MSG_SET_BLOCK, payload, codec.FLAG_WANT_ACK, seq=int(seq),
        )
        if sent is None:
            return "not_sent"
        return None

    def _on_block_status(self, ev: dict) -> None:
        kind = str(ev.get("kind") or "")
        if kind == "readback":
            self._block_read_slot = None if ev.get("slot") is None else int(ev["slot"])
            self._block_read_seq = None
            self._block_read_tries = 0
            self._block_read_at = 0.0
            self._safe_cb("on_block_ack", ev)
            return
        if kind == "stale_layout":
            self._clear_block_readback()
            self._block_tx = None
            with self._lock:
                self._block_queue.clear()
            self.drop_param_writes()
            self._refresh_authoritative_state(self._clock())
            self._start_block_desc_read()
        self._safe_cb("on_block_ack", ev)

    def _tick_block_readback(self, now: float) -> None:
        if self._block_read_slot is None:
            return
        if not self._blocks.holding_readback:
            self._clear_block_readback()
            return
        if self._block_read_seq is not None and (now - self._block_read_at) < block_write.ACK_TIMEOUT_S:
            return
        if self._block_read_tries >= 3:
            self._abort_block_readback("unconfirmed")
            return
        slot = int(self._block_read_slot)
        payload = proto_v1.encode_get_block_desc(slot, 1)
        seq = self._send_frame(
            proto_v1.MSG_GET_BLOCK_DESC, payload, codec.FLAG_WANT_ACK,
        )
        if seq is None:
            return
        self._block_read_seq = int(seq) & 0xFF
        self._block_read_at = float(now)
        self._block_read_tries += 1

    def _clear_block_readback(self) -> None:
        self._block_read_slot = None
        self._block_read_seq = None
        self._block_read_at = 0.0
        self._block_read_tries = 0

    def _abort_block_readback(self, reason: str) -> None:
        self._blocks.fail_readback(reason)
        self._block_tx = None
        with self._lock:
            self._block_queue.clear()
        self._clear_block_readback()
        self._arm_write_recovery(self._clock())

    def _accept_block_readback(self, payload: bytes) -> None:
        slot = self._block_read_slot
        if slot is None:
            return
        try:
            frame = proto_v1.decode_block_desc(payload)
        except proto_v1.ProtoDecodeError:
            return
        live = self._live_model()
        if live is not None and int(frame.layout_fp) != int(live.layout_fp):
            self._abort_block_readback("stale_layout")
            return
        match = None
        for rec in frame.records:
            if int(rec.slot) == int(slot):
                match = rec
                break
        if match is None:
            return
        enabled = 1 if match.is_enabled else 0
        self._clear_block_readback()
        self._blocks.note_readback(int(slot), int(enabled), self._clock())
        self._apply_block_record_flags(int(slot), int(match.flags))
        self._safe_cb("on_block", {
            "slot": int(slot),
            "enabled": int(enabled),
            "flags": int(match.flags),
            "layout_fp": int(frame.layout_fp),
            "state_revision": int(frame.state_revision),
            "origin_session_id": 0 if self._link is None else int(self._link.session_id),
            "readback": True,
        })

    def _reject_queued_blocks(self, reason: str) -> None:
        with self._lock:
            queued = self._block_queue
            self._block_queue = []
        self._blocks.reset()
        self._block_tx = None
        for item in queued:
            self._safe_cb("on_block_ack", {
                "ok": False,
                "kind": "rejected",
                "status": "rejected",
                "slot": item.get("slot"),
                "slot_name": item.get("slot_name"),
                "enabled": item.get("enabled"),
                "pending": None,
                "reason": reason,
                "result": None,
            })

    def _apply_block_record_flags(self, slot: int, flags: int) -> None:
        if self._block_catalog is None:
            return
        fl = int(flags) & 0xFF
        records = []
        for rec in self._block_catalog.records:
            if int(rec.slot) == int(slot):
                records.append(
                    proto_v1.SlotRecord(
                        slot=rec.slot,
                        flags=fl,
                        name=rec.name,
                        type_id=rec.type_id,
                        extra_tlvs=rec.extra_tlvs,
                    )
                )
            else:
                records.append(rec)
        self._block_catalog = block_read.BlockCatalog(
            layout_fp=int(self._block_catalog.layout_fp),
            state_revision=int(self._block_catalog.state_revision),
            records=tuple(records),
        )

    def _tick_blocks(self, now: float) -> None:
        self._tick_block_readback(now)
        self._tick_block_desc(now)
        self._maybe_finish_write_recovery()
        if not self._connected or not self._link_ready:
            if self._block_queue or self._blocks.pending:
                self.drop_block_writes()
            return
        if self._write_recovery_failed:
            if self._block_queue or self._blocks.pending:
                self._reject_queued_blocks(self._write_recovery_error or "recovery_failed")
            return
        if self._write_recovery and not self._write_recovery_ready():
            return
        if self._block_catalog is None and self._block_reader.active:
            return
        if self._granted_role < proto_v1.ROLE_CONTROLLER or not self._can_write:
            if self._block_queue or self._blocks.pending:
                self._reject_queued_blocks("unauthorized")
            return
        context = self._block_context()
        if context is None:
            if self._block_queue or self._blocks.pending:
                self.drop_block_writes()
            return
        with self._lock:
            queued = self._block_queue
            self._block_queue = []
        for item in queued:
            self._blocks.offer(self._complete_block_intent(item, context))
        self._blocks.tick(now, allow=True, context=context)

    # ---- §16 BYPASS write --------------------------------------------------

    def _bypass_context(self) -> Optional[dict]:
        live = self._live_model()
        if live is None:
            return None
        link = self._link
        return {
            "layout_fp": int(live.layout_fp),
            "epoch": int(live.epoch),
            "session_id": 0 if link is None else int(link.session_id),
            "boot_id": 0 if link is None else int(link.device.boot_id),
        }

    def _bypass_advertised(self) -> bool:
        return (
            self._dsp_caps is not None
            and self._dsp_caps.has(proto_v1.FEAT_BYPASS_RW)
        )

    def _admit_bypass(self, intent: dict) -> Optional[str]:
        if not self._connected or not self._link_ready:
            return "offline"
        if not self._traffic_ready():
            return "defer"
        if self._write_recovery and not self._write_recovery_ready():
            return "defer"
        if (
            self._preset_job is not None
            or self._param_read_index is not None
            or self._block_read_slot is not None
            or self._bypass_read_wanted
        ):
            return "defer"
        if self._granted_role < proto_v1.ROLE_CONTROLLER or not self._can_write:
            return "unauthorized"
        if not self._bypass_advertised():
            return "unsupported"
        if not self._bypass_state_valid:
            return "unavailable"
        if not self._bypass.has_inflight and self._outstanding_requests() >= self._max_inflight():
            return "defer"
        live = self._live_model()
        if live is None:
            return "defer"
        link = self._link
        if link is not None:
            if int(intent.get("session_id") or 0) != int(link.session_id):
                return "stale_session"
            if int(intent.get("boot_id") or 0) != int(link.device.boot_id):
                return "stale_boot"
        if int(intent.get("epoch") or 0) != int(live.epoch):
            return "stale_epoch"
        if int(intent.get("layout_fp") or 0) != int(live.layout_fp):
            return "stale_layout"
        if bypass_write.intent_on(intent) is None:
            return "bad_arg"
        return bypass_write.rejection(
            role=self._granted_role, can_write=self._can_write,
        )

    def _send_set_bypass(self, intent: dict) -> Optional[int]:
        gate = self._admit_bypass(intent)
        if gate:
            return None
        on = bypass_write.intent_on(intent)
        if on is None:
            return None
        rev = intent.get("state_revision")
        expected: Optional[int] = None
        if (
            self._conn is not None
            and self._conn.link is not None
            and self._conn.link.info.has(proto_v1.PROTO_FEAT_EXPECTED_REVISION)
            and rev is not None
        ):
            expected = int(rev) & 0xFFFFFFFF
        payload = proto_v1.encode_bypass(int(on), expected)
        seq = self._send_frame(proto_v1.MSG_BYPASS, payload, codec.FLAG_WANT_ACK)
        if seq is None:
            return None
        self._bypass_tx = (int(seq) & 0xFF, payload)
        return seq

    def _retransmit_set_bypass(self) -> Optional[str]:
        stored = self._bypass_tx
        if stored is None:
            return "not_sent"
        inflight = self._bypass.inflight_intent()
        if inflight is not None:
            gate = self._admit_bypass(inflight)
            if gate:
                return gate
        seq, payload = stored
        sent = self._send_frame(
            proto_v1.MSG_BYPASS, payload, codec.FLAG_WANT_ACK, seq=int(seq),
        )
        if sent is None:
            return "not_sent"
        return None

    def _on_bypass_status(self, ev: dict) -> None:
        kind = str(ev.get("kind") or "")
        if kind == "readback":
            self._bypass_read_wanted = True
            self._bypass_read_seq = None
            self._bypass_read_tries = 0
            self._bypass_read_at = 0.0
            self._safe_cb("on_bypass_ack", ev)
            return
        if kind == "stale_layout":
            self._bypass_tx = None
            with self._lock:
                self._bypass_queue.clear()
            self.drop_param_writes()
            self._refresh_authoritative_state(self._clock())
        self._safe_cb("on_bypass_ack", ev)

    def _recovery_bypass_read_due(self) -> bool:
        return (
            self._write_recovery
            and not self._write_recovery_failed
            and self._write_recovery_need_bypass
            and not self._write_recovery_need_state
            and not self._write_recovery_need_blocks
        )

    def _maybe_arm_recovery_bypass_read(self) -> None:
        if not self._recovery_bypass_read_due():
            return
        if self._bypass_read_wanted:
            return
        self._bypass_read_wanted = True
        self._bypass_read_seq = None
        self._bypass_read_payload = b""
        self._bypass_read_tries = 0
        self._bypass_read_at = 0.0

    def _tick_write_recovery_bypass(self, now: float) -> None:
        if not self._recovery_bypass_read_due():
            return
        if not self._connected or not self._link_ready or not self._traffic_ready():
            return
        self._maybe_arm_recovery_bypass_read()
        self._tick_bypass_readback(now)

    def _tick_bypass_readback(self, now: float) -> None:
        if not self._bypass_read_wanted:
            return
        if self._bypass_read_seq is not None and (now - self._bypass_read_at) < bypass_write.ACK_TIMEOUT_S:
            return
        if self._bypass_read_tries >= 3:
            if self._recovery_bypass_read_due():
                self._bypass_read_wanted = False
                self._bypass_read_seq = None
                self._bypass_read_payload = b""
                self._bypass_read_tries = 0
                self._fail_write_recovery("bypass_unavailable")
            else:
                self._abort_bypass_readback("unconfirmed")
            return
        payload = self._bypass_read_payload or proto_v1.encode_bypass_read()
        if self._bypass_read_seq is None:
            if self._outstanding_requests() >= self._max_inflight():
                return
            seq = self._send_frame(
                proto_v1.MSG_BYPASS, payload, codec.FLAG_WANT_ACK,
            )
            if seq is None:
                return
            self._bypass_read_seq = int(seq) & 0xFF
            self._bypass_read_payload = payload
        else:
            # Same seq: a retry is not a second transaction.
            sent = self._send_frame(
                proto_v1.MSG_BYPASS, payload, codec.FLAG_WANT_ACK,
                seq=int(self._bypass_read_seq),
            )
            if sent is None:
                return
        self._bypass_read_at = float(now)
        self._bypass_read_tries += 1

    def _abort_bypass_readback(self, reason: str) -> None:
        self._bypass.fail_readback(reason)
        self._bypass_tx = None
        with self._lock:
            self._bypass_queue.clear()
        self._bypass_read_wanted = False
        self._bypass_read_seq = None
        self._bypass_read_payload = b""
        # The last BYPASS_STATE is no longer trustworthy. DSP_STATE / BLOCK_DESC
        # do not restore write readiness; only a newer BYPASS_STATE does.
        self._bypass_state_valid = False
        self._bypass_rev = None
        self._safe_cb("on_bypass", {"available": False, "invalidated": True})
        self._arm_write_recovery(self._clock())
        self._write_recovery_need_bypass = True

    def _reject_queued_bypass(self, reason: str) -> None:
        with self._lock:
            self._bypass_queue.clear()
        self._bypass.reset()
        self._bypass_tx = None
        if reason:
            self._safe_cb("on_bypass_ack", {
                "ok": False, "kind": "rejected", "status": "rejected",
                "reason": reason,
            })

    def _complete_bypass_intent(self, item: dict, context: dict) -> dict:
        intent = dict(item)
        intent.setdefault("layout_fp", int(context["layout_fp"]))
        intent.setdefault("epoch", int(context["epoch"]))
        intent.setdefault("session_id", int(context["session_id"]))
        intent.setdefault("boot_id", int(context["boot_id"]))
        return intent

    def _tick_bypass(self, now: float) -> None:
        if not self._connected or not self._link_ready:
            if self._bypass_queue or self._bypass.pending or self._bypass_read_wanted:
                self.drop_bypass_writes()
            return
        if self._write_recovery_failed:
            if self._bypass_queue or self._bypass.pending or self._bypass_read_wanted:
                self._reject_queued_bypass(self._write_recovery_error or "recovery_failed")
            return
        if self._write_recovery and not self._write_recovery_ready():
            return
        if self._preset_job is not None:
            return
        if self._granted_role < proto_v1.ROLE_CONTROLLER or not self._can_write:
            if self._bypass_queue or self._bypass.pending or self._bypass_read_wanted:
                self._reject_queued_bypass("unauthorized")
            return
        self._tick_bypass_readback(now)
        context = self._bypass_context()
        if context is None:
            if self._bypass_queue or self._bypass.pending:
                self.drop_bypass_writes()
            return
        st = self._state_bypass_known()
        with self._lock:
            queued = self._bypass_queue
            self._bypass_queue = []
        for item in queued:
            intent = self._complete_bypass_intent(item, context)
            if st is not None:
                intent.setdefault("known", int(st.get("on", 0)))
                intent.setdefault("state_revision", int(st.get("state_revision", 0)))
            self._bypass.offer(intent)
        self._bypass.tick(now, allow=True, context=context)

    def _state_bypass_known(self) -> Optional[dict]:
        # Last authoritative bypass pushed through on_bypass callback lives in bridge only;
        # transport keeps no copy — known is optional on offer from bridge intent.
        return None

    def _on_block_event_frame(self, payload: bytes) -> None:
        try:
            ev = proto_v1.decode_block_event(payload)
        except proto_v1.ProtoDecodeError:
            return
        live = self._live_model()
        if live is not None and int(ev.layout_fp) != int(live.layout_fp):
            self.drop_block_writes()
            self._refresh_authoritative_state(self._clock())
            return
        enabled = 1 if ev.is_enabled else 0
        self._blocks.note_block_event(int(ev.slot), enabled, self._clock())
        if self._block_reader.active:
            self._block_reader.note_block_event(
                int(ev.slot), int(ev.flags), int(ev.state_revision),
            )
        self._apply_block_record_flags(int(ev.slot), int(ev.flags))
        if self._block_catalog is not None:
            self._block_catalog = block_read.BlockCatalog(
                layout_fp=int(self._block_catalog.layout_fp),
                state_revision=int(ev.state_revision),
                records=self._block_catalog.records,
            )
        self._safe_cb("on_block", {
            "slot": int(ev.slot),
            "enabled": enabled,
            "flags": int(ev.flags),
            "layout_fp": int(ev.layout_fp),
            "state_revision": int(ev.state_revision),
            "origin_session_id": int(ev.origin_session_id),
        })

    # ---- v0.1 model session (serial thread only) -------------------------

    def _start_model_session(self) -> None:
        """Arm a model read on a fresh connection. Serial thread only.

        With the v1.0 handshake enabled this is not called on open: the model
        read belongs after §1.1 step 4, so ``_on_link_ready`` starts it instead.
        """
        if not self._model_enabled:
            return
        if self._model is None:
            self._model = ms.ModelSession(
                self._send_model_frame,
                clock=self._clock,
                on_model=self._on_model_ready,
            )
        # Always arm the pass: a fresh session is created idle, so relying on a
        # later BOOTED to start it would leave the model unread on a module that
        # does not send one after this point.
        self._model.start(self._clock())

    # ---- v1.0 connection session (serial thread only) --------------------

    def _start_connection_session(self) -> None:
        """Arm the handshake of §1.1. The model read waits for its result."""
        if not self._conn_enabled:
            return
        self._conn_fell_back = False
        if self._conn is None:
            self._conn = conn.ConnectionSession(
                self._send_model_frame,
                clock=self._clock,
                client_id=self._client_id(),
                requested_role=self._requested_session_role,
                on_link=self._on_link_ready,
            )
        self._conn.start(self._clock())

    def _client_id(self) -> bytes:
        """A stable 16-byte identity of this pult (§2.2 ``client_id``).

        Derived from the machine name so two pults on one PC do not look alike,
        and so the module can tell them apart across reconnects.
        """
        seed = f"SB16remote:{socket.gethostname()}".encode("utf-8")
        return hashlib.sha256(seed).digest()[:16]

    def _on_link_ready(self, link: object) -> None:
        self._link_ready = True
        self._link = link
        # §2.2: an Observer may read and receive meters, nothing else.
        self._granted_role = int(
            getattr(link, "granted_role", proto_v1.ROLE_CONTROLLER)
        )
        self._can_write = bool(getattr(link, "can_write", True))
        self._safe_cb("on_link", link)
        # §1.1 steps 5-7 (CAPS/DESC/STATE) come after the session is agreed.
        self._start_model_session()
        if not self._model_enabled:
            self._set_model_ready()

    # ---- readiness gates (serial thread only) ----------------------------

    def _reset_readiness(self) -> None:
        self._link_ready = False
        self._refresh_preset_blocks = False
        self._model_ready = False
        self._can_write = True
        self._granted_role = proto_v1.ROLE_CONTROLLER
        self._link = None
        self._write_recovery = False
        self._write_recovery_need_state = False
        self._write_recovery_need_blocks = False
        self._write_recovery_need_bypass = False
        self._write_recovery_failed = False
        self._write_recovery_error = ""
        self._recovery_seq = 0
        self._block_catalog_seq = 0
        self._reset_load_poll()
        self._reset_eq_curve()
        self.drop_bypass_writes()
        self._bypass_state_valid = False
        self._bypass_rev = None

    def _set_model_ready(self) -> None:
        """The model read is resolved (done, or known to be v0): traffic may start.

        On a v1 link the meter list is read next (§19) and the subscription waits
        for it, because a BLOCK_METERS tail needs the numbers it declares.
        """
        if self._model_ready:
            return
        self._model_ready = True
        self._capture_dsp_caps()
        if self._link_ready and self._block_desc_advertised():
            self._start_block_desc_read()
        if self._link_ready and self._meter_desc_advertised():
            self._start_meter_list_read()
        elif self._link_ready:
            self._schedule_device_state_reads()
        elif self._conn_enabled:
            # Handshake gave up (v0 / silent module): no v1 device-state pass.
            self._device_state_done = True
        self._reset_subscription_state()

    def _poll_model_ready(self) -> None:
        """A v0 / failed model read never calls ``on_model``; its phase says it is over."""
        if not self._conn_enabled or self._model_ready or self._model is None:
            return
        if self._model.phase in (ms.READY, ms.V0, ms.FAILED):
            self._set_model_ready()

    def _traffic_ready(self) -> bool:
        """SUBSCRIBE and SET_VOLUME may be sent. Without the handshake: always."""
        if not self._conn_enabled:
            return True
        if not self._model_ready:
            return False
        if self._link_ready and not self._device_state_done:
            return False
        return True

    def _accept_device_state_push(self) -> bool:
        """Deliver unsolicited BYPASS_STATE / DSP_VOLUME only in steady state.

        On the v1 path anything that is not an in-flight device-state read is
        dropped until the initial read pass finishes, so a late reply from the
        previous session cannot repopulate state mid-rehandshake.
        """
        if not self._conn_enabled:
            return True
        if self._write_recovery and self._write_recovery_need_bypass:
            return True
        return self._device_state_done

    def _subscription_ready(self) -> bool:
        if not self._traffic_ready():
            return False
        # A v1 link subscribes after the meter list outcome is known (list read,
        # refused, or given up), so the first SUBSCRIBE already has its tail.
        if self._link_ready and self._meter_read_wanted:
            return False
        if self._link_ready and not self._device_state_done:
            return False
        return True

    def _conn_fallback_if_needed(self) -> None:
        """A module that is not DFE v1.0 must still get the v0/v0.1 read.

        §1.2: the same PING exists in other protocols, so a handshake that fails
        says nothing about whether ``GET_CAPS``/``DESC``/``STATE`` work. Rather
        than leaving the pult with no model at all, the old read starts once.
        """
        if self._conn is None or self._conn_fell_back:
            return
        if self._conn.phase != conn.FAILED:
            return
        self._conn_fell_back = True
        log.info("connection session gave up; falling back to the v0.1 model read")
        self._start_model_session()
        if not self._model_enabled:
            self._set_model_ready()

    def _stop_model_session(self) -> None:
        if self._model is not None:
            self._model.stop()
        if self._conn is not None:
            self._conn.stop()

    def _send_model_frame(
        self, msg_type: int, payload: bytes, want_ack: bool,
        seq: Optional[int] = None,
    ) -> Optional[int]:
        """The session's write path. Called from the serial thread's tick/frame.

        ``seq`` is passed through for §4.2 retries: the module recognises a repeat
        by the (type, seq, content) triple, so a retry must reuse the same number.
        """
        return self._send_frame(
            msg_type, payload, codec.FLAG_WANT_ACK if want_ack else 0, seq=seq
        )

    def _on_model_ready(self, model: object) -> None:
        if self._write_recovery and not self._write_recovery_failed:
            self._write_recovery_need_state = False
            if self._write_recovery_need_blocks:
                self._start_block_desc_read()
            self._maybe_finish_write_recovery()
        if self._refresh_preset_blocks:
            self._refresh_preset_blocks = False
            if self._model_ready and not self._write_recovery_need_blocks:
                self._start_block_desc_read()
        self._safe_cb("on_model", model)
        if self._conn_enabled:
            self._set_model_ready()

    # ---- caps gate (§6.1) and device state reads (§16, §17) --------------

    def _capture_dsp_caps(self) -> None:
        caps: Optional[codec.Caps] = None
        if self._model is not None:
            if self._model.model is not None:
                caps = self._model.model.caps
            else:
                caps = self._model.advertised_caps
        self._dsp_caps = caps

    def _block_desc_advertised(self) -> bool:
        return (
            self._dsp_caps is not None
            and self._dsp_caps.has(proto_v1.FEAT_BLOCK_DESC)
        )

    def _meter_desc_advertised(self) -> bool:
        if self._dsp_caps is None:
            return False
        return self._dsp_caps.has(proto_v1.FEAT_METER_DESC)

    def _preset_storage_advertised(self) -> bool:
        if not self._link_ready or not self._model_ready:
            return False
        if self._dsp_caps is None:
            return False
        return self._dsp_caps.has(proto_v1.FEAT_PRESET_STORAGE)

    def _reset_device_state(self) -> None:
        self.line.reset()
        self._dsp_caps = None
        with self._scope_lock:
            self._finish_scope()
            self._finish_spectrum()
            self._spectrum_next = 0.
            self._scope_next = 0.
        self._device_state_armed = False
        self._device_state_done = True
        self._device_read_queue = []
        self._device_read_active = False
        self._device_read_kind = None
        self._device_read_seq = None
        self._device_read_deadline = 0.0
        self._device_read_attempts = 0
        self._bypass_unavailable_sent = False
        self._bypass_state_valid = False
        self._bypass_rev = None

    def _schedule_device_state_reads(self) -> None:
        if self._device_state_armed or not self._link_ready:
            return
        if self._meter_read_wanted:
            return
        self._device_state_armed = True
        queue: List[str] = []
        if self._dsp_caps is not None and self._dsp_caps.has(proto_v1.FEAT_BYPASS_RW):
            queue.append("bypass")
        else:
            self._report_bypass_unavailable()
        queue.append("volume")
        self._device_read_queue = queue
        if not queue:
            self._device_state_done = True

    def _meter_list_phase_done(self) -> None:
        self._schedule_device_state_reads()

    def _report_bypass_unavailable(self) -> None:
        if self._bypass_unavailable_sent:
            return
        self._bypass_unavailable_sent = True
        self._safe_cb("on_bypass", {"available": False})

    def _bypass_origin_is_local(self, origin: int) -> bool:
        """A pushed state is our write only when its origin is this channel.

        Origin 0 is console, memory or automation (§2.1): authoritative for the
        button, not proof that the write we sent is what landed.
        """
        origin = int(origin)
        if origin == 0:
            return False
        ids = set()
        link = self._link
        if link is not None:
            ids.add(int(link.session_id))
            info = getattr(link, "info", None)
            if info is not None:
                ids.add(int(getattr(info, "session_id", 0) or 0))
        ids.discard(0)
        if not ids:
            return True
        return origin in ids

    def _take_bypass_state(self, payload: bytes) -> Optional[dict]:
        try:
            st = proto_v1.decode_bypass_state(payload)
        except proto_v1.ProtoDecodeError:
            return None
        if st.on not in (0, 1) or st.transitioning not in (0, 1):
            return None
        if (
            self._bypass_state_valid
            and self._bypass_rev is not None
            and int(st.state_revision) < int(self._bypass_rev)
        ):
            return None
        self._bypass_state_valid = True
        self._bypass_rev = int(st.state_revision)
        self._bypass_unavailable_sent = True
        if self._write_recovery_need_bypass:
            self._write_recovery_need_bypass = False
            if self._write_recovery and not self._write_recovery_failed:
                self._maybe_finish_write_recovery()
        return {
            "available": True,
            "on": int(st.on),
            "transitioning": int(st.transitioning),
            "state_revision": int(st.state_revision),
            "origin_session_id": int(st.origin_session_id),
        }

    def _emit_bypass_state(self, payload: bytes) -> None:
        info = self._take_bypass_state(payload)
        if info is None:
            return
        self._safe_cb("on_bypass", info)

    def _dispatch_bypass_state(self, payload: bytes) -> None:
        info = self._take_bypass_state(payload)
        if info is None:
            return
        self._safe_cb("on_bypass", info)
        now = self._clock()
        if self._bypass_read_wanted:
            self._bypass_read_wanted = False
            self._bypass_read_seq = None
            self._bypass_read_payload = b""
            self._bypass.note_readback(int(info["on"]), int(info["transitioning"]), now)
        else:
            self._bypass.note_bypass_state(
                int(info["on"]), int(info["transitioning"]), now,
                state_revision=int(info["state_revision"]),
                local=self._bypass_origin_is_local(int(info["origin_session_id"])),
            )

    def _finish_device_read(self, *, failed: bool = False) -> None:
        kind = self._device_read_kind
        if failed:
            if kind == "bypass":
                self._safe_cb("on_error", {"kind": "bypass_read", "detail": "failed"})
                self._report_bypass_unavailable()
            elif kind == "volume":
                self._safe_cb("on_error", {"kind": "volume_read", "detail": "failed"})
        self._device_read_active = False
        self._device_read_kind = None
        self._device_read_seq = None
        self._device_read_deadline = 0.0
        self._device_read_attempts = 0

    def _send_device_read(self, kind: str) -> None:
        if kind == "bypass":
            msg_type = proto_v1.MSG_BYPASS
            payload = proto_v1.encode_bypass_read()
        else:
            msg_type = proto_v1.MSG_VOLUME
            payload = proto_v1.encode_volume_read()
        self._device_read_seq = self._send_frame(
            msg_type, payload, codec.FLAG_WANT_ACK,
        )

    def _tick_device_state_reads(self, now: float) -> None:
        if self._device_state_done or not self._device_state_armed:
            return
        if self._meter_read_wanted:
            return
        if not self._device_read_queue and not self._device_read_active:
            self._device_state_done = True
            self._reset_subscription_state()
            return
        if self._device_read_active:
            if self._device_read_deadline and now < self._device_read_deadline:
                return
            if self._device_read_deadline:
                self._device_read_attempts += 1
                if self._device_read_attempts >= DEVICE_READ_RETRIES:
                    self._finish_device_read(failed=True)
                    if not self._device_read_queue:
                        self._device_state_done = True
                        self._reset_subscription_state()
                    return
            self._send_device_read(self._device_read_kind or "volume")
            self._device_read_deadline = now + DEVICE_READ_TIMEOUT_S
            return
        kind = self._device_read_queue.pop(0)
        self._device_read_active = True
        self._device_read_kind = kind
        self._device_read_attempts = 0
        self._device_read_deadline = 0.0
        self._send_device_read(kind)
        self._device_read_deadline = now + DEVICE_READ_TIMEOUT_S

    def _unpack_volume_payload(self, payload: bytes) -> Optional[dict]:
        if len(payload) >= proto_v1.VOLUME_STATE_SIZE:
            try:
                st = proto_v1.decode_volume_state(payload)
            except proto_v1.ProtoDecodeError:
                pass
            else:
                return {
                    "volume_cdb": int(st.volume_cdb),
                    "mute": 1 if st.mute else 0,
                    "balance_db": int(st.balance_db),
                    "owner": int(st.owner),
                    "state_revision": int(st.state_revision),
                    "origin_session_id": int(st.origin_session_id),
                }
        return codec.unpack_volume(payload)


    # ---- meter list (§19) and named readings (§19.1, §20) ----------------

    def _start_meter_list_read(self) -> None:
        """Arm one paged METER_DESC read for this session (§19). Serial thread only."""
        if self._meter_list_started:
            return
        self._meter_list_started = True
        self._meter_read_wanted = True
        self._meter_read_attempts = 0
        self._meter_read_pages = 0
        self._meter_read_seq = None
        self._meter_read_deadline = 0.0

    def _stop_meter_list_read(self) -> None:
        self._meter_list_started = False
        self._meter_read_wanted = False
        self._meter_reader.stop()
        self._meter_book.clear()

    def _on_meter_list(self, records, meters_fp) -> None:
        """The list is complete: install it and re-issue the subscription (§18)."""
        self._meter_book.load(records, meters_fp)
        self._meter_read_wanted = False
        missing = self._meter_book.missing_from(
            [m.meter_id for m in meters_registry.PUBLISHED_METERS]
        )
        self._safe_cb("on_meter_list", {
            "count": len(records),
            "meters_fp": int(meters_fp),
            "missing": missing,
            "card_missing": self._meter_book.missing_from(
                [m.meter_id for m in meters_registry.CARD_METERS] + list(meters_registry.MONO_IDS)
            ),
        })
        self._meter_list_phase_done()
        # §18: the mask tail needs the numbers, so the subscription is re-sent now.
        if self._want_subscription():
            self._sub_send_once = True
            self._reset_subscription_state()

    def _tick_meter_list(self, now: float) -> None:
        """Drive the paged read: send the next page, retry a lost one, give up."""
        if not self._meter_read_wanted:
            return
        if self._meter_reader.phase == meters_registry.MeterListReader.FAILED:
            # The list did not arrive: keep levels working, warn once.
            self._meter_read_wanted = False
            self._meter_list_started = False
            self._safe_cb("on_error", {"kind": "meter_list", "detail": "read failed"})
            self._meter_list_phase_done()
            return
        pages = self._meter_reader.page_count
        if pages != self._meter_read_pages:
            # A page arrived: the retry budget covers one lost frame, so it
            # starts over for the next one. Without this a long list would
            # spend the budget on earlier pages and give up mid-read.
            self._meter_read_pages = pages
            self._meter_read_attempts = 0
            self._meter_read_deadline = 0.0
        if self._meter_reader.phase == meters_registry.MeterListReader.IDLE:
            payload = self._meter_reader.start()
        else:
            payload = self._meter_reader.wants_page()
            if payload is None:
                self._meter_read_wanted = False
                return
        if self._meter_read_deadline and now < self._meter_read_deadline:
            return
        if self._meter_read_deadline:
            self._meter_read_attempts += 1
            if self._meter_read_attempts >= METER_LIST_RETRIES:
                self._meter_read_wanted = False
                self._meter_reader.stop()
                self._safe_cb("on_error", {"kind": "meter_list", "detail": "timeout"})
                self._meter_list_phase_done()
                return
        self._meter_read_seq = self._send_frame(
            proto_v1.MSG_GET_METER_DESC, payload, codec.FLAG_WANT_ACK
        )
        self._meter_read_deadline = now + METER_LIST_TIMEOUT_S

    # ---- device presets (§26; user-initiated, one op at a time) ----------

    def _clear_preset_job(self) -> None:
        self._upload.stop()
        self._upload_phase = None
        self._preset_job = None
        self._preset_read_seq = None
        self._preset_deadline = 0.0
        self._preset_attempts = 0
        self._preset_pages = 0
        self._preset_apply_id = None
        self._preset_apply_ack = False
        self._preset_apply_saw_event = False
        self._preset_apply_saw_resync = False
        self._preset_apply_deadline = 0.0
        self._preset_list_reader.stop()
        self._preset_content_reader = None

    def _reset_preset_ops(self) -> None:
        self._clear_preset_job()
        self._preset_slot_states = {}
        self._preset_probe_queue = []
        self._preset_probe_event = {}
        self._safe_cb("on_device_presets", {"kind": "invalidated"})

    def _preset_op_ready(self) -> bool:
        if not self._preset_storage_advertised():
            return False
        if not self._traffic_ready():
            return False
        return True

    def _fail_preset_job(self, detail: str) -> None:
        kind = self._preset_job or "unknown"
        if kind == "probe":
            self._finish_preset_probe({"FAILED": "error", "NOT_FOUND": "empty"}.get(detail))
            return
        self._clear_preset_job()
        self._safe_cb("on_device_presets", {"kind": "error", "op": kind, "detail": detail})

    def _finish_preset_list(self, merged: device_presets.PresetListPage) -> None:
        items = [device_presets.entry_to_dict(e) for e in merged.presets]
        self._clear_preset_job()
        meta = getattr(self, "_preset_metadata", {})
        self._preset_probe_event = {
            "kind": "list",
            "items": items,
            "meta": meta,
            "max_presets": merged.max_presets,
            "max_size": merged.max_size,
        }
        for slot in meta.get("slots", []):
            if slot["populated"]:
                self._preset_slot_states.pop(slot["id"], None)
        self._preset_probe_queue = [
            slot["id"] for slot in meta.get("slots", [])
            if not slot["populated"] and slot["id"] not in self._preset_slot_states
        ]
        self._next_preset_probe()

    def _next_preset_probe(self) -> None:
        """Ask for the next unexplained slot, or publish the finished list."""
        if self._preset_probe_queue:
            with self._lock:
                self._preset_apply_id = bytes.fromhex(self._preset_probe_queue.pop(0))
                self._preset_job = "probe"
            return
        event, self._preset_probe_event = self._preset_probe_event, {}
        for slot in event["meta"].get("slots", []):
            slot["state"] = "ok" if slot["populated"] else \
                self._preset_slot_states.get(slot["id"], "unknown")
        self._safe_cb("on_device_presets", event)

    def _finish_preset_probe(self, state: Optional[str]) -> None:
        """Store a definite answer; no answer stays unknown and is not cached."""
        if state is not None and self._preset_apply_id is not None:
            self._preset_slot_states[self._preset_apply_id.hex()] = state
        self._clear_preset_job()
        self._next_preset_probe()

    def _on_preset_list_done(self, merged: device_presets.PresetListPage) -> None:
        self._finish_preset_list(merged)

    def _on_preset_content_done(self, content, size: int) -> None:
        if self._preset_job == "probe":
            # Filled after the list was read; the next list will show it.
            self._finish_preset_probe(None)
            return
        pid = self._preset_apply_id
        summary = device_presets.summarize_content(content)
        self._clear_preset_job()
        self._safe_cb("on_device_presets", {
            "kind": "preview",
            "id": device_presets.preset_id_hex(pid) if pid else "",
            "size": int(size),
            "summary": summary,
        })

    def _refresh_after_preset_apply(self, now: float) -> None:
        if self._model is not None and self._model.phase in (ms.READY, ms.V0):
            self._refresh_preset_blocks = True
            self._model.reset(now, "preset applied")
            self._model.start(now)
        self._device_state_armed = False
        self._device_state_done = False
        self._device_read_queue = []
        self._device_read_active = False
        self._schedule_device_state_reads()

    def _maybe_finish_preset_apply(self, now: float) -> None:
        if self._preset_job != "apply":
            return
        if not self._preset_apply_ack:
            return
        if not (self._preset_apply_saw_event and self._preset_apply_saw_resync):
            if self._preset_apply_deadline and now < self._preset_apply_deadline:
                return
            self._fail_preset_job("preset apply: events timeout")
            return
        pid = self._preset_apply_id
        self._clear_preset_job()
        self._refresh_after_preset_apply(now)
        self._safe_cb("on_device_presets", {
            "kind": "applied",
            "id": device_presets.preset_id_hex(pid) if pid else "",
        })

    def _note_preset_event(self, ev: dict, now: float) -> None:
        if self._preset_job != "apply" or not self._preset_apply_ack:
            return
        code = ev.get("code")
        if code == proto_v1.EVT_PRESET_APPLIED:
            pid = ev.get("preset_id")
            if isinstance(pid, str):
                try:
                    pid = device_presets.preset_id_from_hex(pid)
                except ValueError:
                    pid = None
            if pid == self._preset_apply_id:
                self._preset_apply_saw_event = True
        elif code == proto_v1.EVT_STATE_RESYNC:
            reason = ev.get("resync_reason")
            if reason == proto_v1.RESYNC_REASON_PRESET:
                self._preset_apply_saw_resync = True
        self._maybe_finish_preset_apply(now)

    def _tick_preset_ops(self, now: float) -> None:
        self._maybe_finish_preset_apply(now)
        with self._lock:
            job = self._preset_job
        if job is None:
            return
        if not self._preset_op_ready():
            return

        if job == "upload":
            if self._ser is None or not self._can_write:
                self._upload_error("disconnected")
                return
            if self._upload_phase != self._upload.phase:
                self._upload_phase = self._upload.phase
                self._safe_cb("on_device_presets", {"kind": "upload_progress", "phase": self._upload_phase})
            self._upload.tick(now)
            return
        if job == "store":
            if self._preset_deadline:
                if now >= self._preset_deadline:
                    self._fail_preset_job("timeout")
                return
            if now >= self._store_after:
                self._preset_read_seq = self._send_frame(*self._store_frame, codec.FLAG_WANT_ACK)
                self._preset_deadline = now + 5.0
            return
        if job == "apply" and self._preset_apply_ack:
            return

        reader = None
        msg_type = 0
        payload = b""
        want_ack = codec.FLAG_WANT_ACK

        if job == "list":
            reader = self._preset_list_reader
            if reader.phase == device_presets.PresetListReader.FAILED:
                self._fail_preset_job("preset list read failed")
                return
            pages = reader.page_count
            if pages != self._preset_pages:
                self._preset_pages = pages
                self._preset_attempts = 0
                self._preset_deadline = 0.0
            if reader.phase == device_presets.PresetListReader.IDLE:
                payload = reader.start()
            else:
                payload = reader.wants_page()
                if payload is None:
                    return
            msg_type = proto_v1.MSG_GET_PRESET_LIST
        elif job in ("read", "probe"):
            if self._preset_content_reader is None and self._preset_apply_id is not None:
                self._preset_content_reader = device_presets.PresetContentReader(
                    self._preset_apply_id, self._on_preset_content_done
                )
            reader = self._preset_content_reader
            if reader is None:
                return
            if reader.phase == device_presets.PresetContentReader.FAILED:
                self._fail_preset_job("preset read failed")
                return
            # A new page restarts the wait: a full snapshot takes more pages than retries.
            pages = reader.page_count
            if pages != self._preset_pages:
                self._preset_pages = pages
                self._preset_attempts = 0
                self._preset_deadline = 0.0
            if reader.phase == device_presets.PresetContentReader.IDLE:
                payload = reader.start()
            else:
                payload = reader.wants_page()
                if payload is None:
                    if reader.phase == device_presets.PresetContentReader.DONE:
                        return
                    return
            msg_type = proto_v1.MSG_GET_PRESET
        elif job == "apply":
            if self._preset_apply_id is None:
                self._fail_preset_job("apply without id")
                return
            if self._preset_deadline and now < self._preset_deadline:
                return
            if self._preset_deadline:
                self._preset_attempts += 1
                if self._preset_attempts >= PRESET_OP_RETRIES:
                    self._fail_preset_job("preset apply unanswered")
                    return
            payload = proto_v1.encode_preset_apply(self._preset_apply_id)
            msg_type = proto_v1.MSG_PRESET_APPLY
            self._preset_read_seq = self._send_frame(msg_type, payload, want_ack)
            self._preset_deadline = now + PRESET_OP_TIMEOUT_S
            return
        else:
            self._fail_preset_job(f"unknown preset job {job!r}")
            return

        if self._preset_deadline and now < self._preset_deadline:
            return
        if self._preset_deadline:
            self._preset_attempts += 1
            if self._preset_attempts >= PRESET_OP_RETRIES:
                self._fail_preset_job(f"{job} timeout")
                return
        self._preset_read_seq = self._send_frame(msg_type, payload, want_ack)
        self._preset_deadline = now + PRESET_OP_TIMEOUT_S

    def _named_meters(self, frame: proto_v1.MetersFrame):
        """Turn one METERS frame into the dict the bridge and UI consume (§19.1)."""
        readings = self._meter_book.decode(frame)
        if not readings:
            return None
        return {
            "mask": frame.streams_mask,
            # Flattened: these reach the bridge state, which is JSON-serialized
            # for js_api, so no dataclass may survive into it.
            "block": meters_registry.plain_readings(readings),
            "clips_total": self._meter_book.clips_total,
        }

    def _discard_volume(self) -> None:
        """Clear all volume TX state under the lock and bump the epoch.

        Callers on non-serial threads (e.g. get_state → no_reply) must not race
        with ``_tick_volume``: a TX that already sampled pending must see the
        epoch change and abort before arming a retry.
        """
        with self._lock:
            self._pending_vol = None
            self._pending_gen = 0
            self._vol_waiting_ack = False
            self._vol_inflight = None
            self._vol_inflight_gen = 0
            self._vol_attempts = 0
            self._vol_seq = 0
            self._vol_epoch += 1

    def _reset_subscription_state_unlocked(self) -> None:
        self._sub_waiting_ack = False
        self._sub_acked = False
        self._sub_confirmed = False
        self._sub_tries = 0
        self._last_meters_at = 0.0

    def _reset_subscription_state(self) -> None:
        with self._lock:
            self._reset_subscription_state_unlocked()
            self._sub_next_at = 0.0

    def _safe_cb(self, name: str, *args) -> None:
        fn = getattr(self._cb, name, None)
        if fn is None:
            return
        try:
            fn(*args)
        except Exception:
            log.exception("PultTransport callback %s failed", name)

    def _send_frame(
        self, msg_type: int, payload: bytes = b"", flags: int = 0, *, seq: Optional[int] = None
    ) -> Optional[int]:
        if self._ser is None:
            return None
        allocated = seq is None
        if seq is None:
            seq = self._seq
        raw = codec.encode_frame(msg_type, payload, flags, seq)
        try:
            self._ser.write(raw)
            self._ser.flush()
            if allocated:
                self._seq = (self._seq + 1) & 0xFF
            return seq
        except (serial.SerialException, OSError):
            self._tx_dropped += 1
            self._need_reconnect = True
            return None

    def _send_subscribe(self, now: float) -> None:
        with self._lock:
            mask, hz = self._sub_mask, self._sub_hz
        seq = self._send_frame(
            codec.MSG_DSP_SUBSCRIBE,
            self._subscribe_payload(mask, hz),
            codec.FLAG_WANT_ACK,
        )
        if seq is not None:
            self._sub_waiting_ack = True
            self._sub_seq = seq
            self._sub_ack_since = now
            self._sub_acked = False
            self._sub_confirmed = False
            self._sub_tries += 1
            # Back off toward ~1 s between tries; never give up permanently.
            delay = min(SUBSCRIBE_BACKOFF_CAP_S, 0.2 * (2 ** max(0, self._sub_tries - 1)))
            self._sub_next_at = now + delay

    def _subscribe_payload(self, mask: int, hz: int) -> bytes:
        """§18: the SUBSCRIBE payload, with the mask tail when BLOCK_METERS is in.

        v1.0 wants ``meters_fp | mask_len | mask`` as soon as bit 6 is set, and the
        mask is a bitmap over meter **numbers** — so it can only be built after the
        module has declared its list (§19). Until then the bit is left out: sending
        it without a tail is BAD_ARG, and sending a guessed tail is STALE_LAYOUT.
        """
        wants_block = bool(mask & proto_v1.STREAM_BLOCK_METERS)
        book = self._meter_book
        if not wants_block or book is None or book.meters_fp is None:
            if wants_block:
                # Not ready yet: fall back to levels only, and the list read will
                # re-issue the subscription once the ids are known.
                mask &= ~proto_v1.STREAM_BLOCK_METERS
            return proto_v1.encode_subscribe(mask, hz)
        selected = [rec.meter_id for _i, rec in book.items()
                    if rec.meter_id in meters_registry.BY_ID
                    or rec.meter_id in meters_registry.MONO_IDS]
        return proto_v1.encode_subscribe(
            mask, hz, book.meters_fp, meters_registry.mask_for(selected, book)
        )

    def _send_unsubscribe(self) -> None:
        self._send_frame(
            codec.MSG_DSP_SUBSCRIBE,
            codec.pack_subscribe(0, 0),
            codec.FLAG_WANT_ACK,
        )

    def _run(self) -> None:
        while not self._stop.is_set():
            if self._ser is None:
                if not self._open_port():
                    self._stop.wait(REOPEN_INTERVAL_S)
                    continue
                if not self._conn_enabled:
                    # The handshake session sends its own PING as §1.1 step 1;
                    # a second one here would just be a duplicate. Without it the
                    # old behaviour stays: PING, then the subscription at once.
                    now = self._clock()
                    self._send_frame(codec.MSG_PING)
                    if self._want_subscription():
                        self._send_subscribe(now)

            if self._need_reconnect:
                self._close_port(notify=True)
                # Wall-clock backoff so a write-fail reopen loop cannot spin; stop() can interrupt.
                self._stop.wait(REOPEN_INTERVAL_S)
                continue

            try:
                chunk = self._ser.read(256)
            except (serial.SerialException, OSError):
                self._close_port(notify=True)
                self._stop.wait(REOPEN_INTERVAL_S)
                continue

            for byte in chunk or b"":
                frame = self._dec.feed(byte)
                if frame is not None:
                    self._handle_frame(frame)

            if self._need_reconnect:
                self._close_port(notify=True)
                self._stop.wait(REOPEN_INTERVAL_S)
                continue

            self._tick_timers(self._clock())

        # stop(): only the serial thread may write — unsubscribe before close.
        # A subscription that was never sent (handshake still running) has
        # nothing to undo, and the module is not ready to be spoken to yet.
        if self._ser is not None and self._connected and self._traffic_ready():
            try:
                self._send_unsubscribe()
            except Exception:
                pass
            self._close_port(notify=True)

    def _want_subscription(self) -> bool:
        with self._lock:
            return bool(self._sub_mask and self._sub_hz)

    def _tick_timers(self, now: float) -> None:
        # The sessions tick first: they own the order of §1.1, and what the
        # timers below may send depends on how far they have got.
        if self._conn is not None:
            self._conn.tick(now)
            self._conn_fallback_if_needed()
        if self._model is not None:
            self._model.tick(now)
        self._poll_model_ready()
        if self._pictures_full(now):
            return

        with self._lock:
            want_ping = self._ping_requested
            if want_ping and self._ping_allowed():
                self._ping_requested = False
            else:
                want_ping = False
        if want_ping:
            self._send_frame(codec.MSG_PING)
        self._tick_volume(now)
        self._tick_subscription(now)
        self._tick_meter_list(now)
        self._tick_device_state_reads(now)
        self._tick_preset_ops(now)
        self._tick_load_poll(now)
        self._tick_eq_curve(now)
        self._tick_params(now)
        self._tick_blocks(now)
        self._tick_write_recovery_bypass(now)
        self._tick_bypass(now)
        self._tick_line(now)
        self._tick_scope(now)
        self._tick_spectrum(now)
        if now - self._last_stats_at >= 1.0:
            self._last_stats_at = now
            self._safe_cb("on_stats", {
                "frames_ok": self._dec.frames_ok,
                "err_crc": self._dec.err_crc,
                "err_len": self._dec.err_len,
                "err_overlong": self._dec.err_overlong,
                "err_escape": self._dec.err_escape,
                "tx_dropped": self._tx_dropped,
            })

    def _ping_allowed(self) -> bool:
        """A caller's PING must not interleave with the handshake's own requests."""
        if not self._conn_enabled or self._conn is None:
            return True
        return self._conn.phase in (conn.DONE, conn.FAILED, conn.IDLE)

    def _tick_volume(self, now: float) -> None:
        if not self._traffic_ready():
            # Handshake or model read still running: a value queued meanwhile
            # stays pending (last-value-wins) and goes out once, after ready.
            return
        if not self._can_write:
            # §2.2: an Observer session has no write rights, so a queued value is
            # dropped here rather than held for a role that may never change.
            with self._lock:
                queued = self._pending_vol is not None
            if queued:
                self._discard_volume()
            return
        if self._vol_waiting_ack and (now - self._vol_sent_at >= ACK_TIMEOUT_S):
            with self._lock:
                newest = self._pending_vol
                newest_gen = self._pending_gen
                epoch = self._vol_epoch
                attempts = self._vol_attempts
                inflight = self._vol_inflight
                inflight_gen = self._vol_inflight_gen

            if attempts < ACK_MAX_RETRIES:
                # Still within budget: retry with newest pending (last-value-wins), else same inflight.
                vol = newest if newest is not None else inflight
                gen = newest_gen if newest is not None else inflight_gen
                if vol is None:
                    with self._lock:
                        if epoch == self._vol_epoch:
                            self._vol_waiting_ack = False
                elif now - self._vol_last_tx_at < VOLUME_MIN_INTERVAL_S:
                    return
                else:
                    if newest is not None:
                        with self._lock:
                            if epoch != self._vol_epoch:
                                return
                            if self._pending_vol == newest:
                                self._pending_vol = None
                                self._pending_gen = 0
                            elif self._pending_vol is not None:
                                vol = self._pending_vol
                                gen = self._pending_gen
                                self._pending_vol = None
                                self._pending_gen = 0
                    if not self._tx_volume(vol, now, is_retry=True, gen=gen, epoch=epoch):
                        return
            else:
                # Exhaustion reports only a value that was actually sent.
                with self._lock:
                    if epoch != self._vol_epoch:
                        return
                    sent = self._vol_inflight
                    sent_gen = self._vol_inflight_gen
                    self._vol_waiting_ack = False
                    self._vol_inflight = None
                    self._vol_inflight_gen = 0
                    self._vol_attempts = 0
                if sent is not None:
                    self._safe_cb("on_error", {
                        "kind": "volume_retries_exhausted",
                        "volume": sent,
                        "gen": sent_gen,
                    })
                    self._safe_cb("on_volume_ack", {
                        "ok": False,
                        "volume": sent,
                        "gen": sent_gen,
                        "result": None,
                        "exhausted": True,
                    })
                # A never-sent pending value stays queued and gets a fresh budget below.

        with self._lock:
            waiting = self._vol_waiting_ack
        if not waiting:
            with self._lock:
                vol = self._pending_vol
                gen = self._pending_gen
                epoch = self._vol_epoch
                self._pending_vol = None
                self._pending_gen = 0
            if vol is not None:
                if now - self._vol_last_tx_at < VOLUME_MIN_INTERVAL_S:
                    with self._lock:
                        if epoch != self._vol_epoch:
                            return
                        # Keep the newest value; do not lose it while throttled.
                        if self._pending_vol is None:
                            self._pending_vol = vol
                            self._pending_gen = gen
                    return
                self._tx_volume(vol, now, is_retry=False, gen=gen, epoch=epoch)

    def _tx_volume(
        self,
        vol: tuple,
        now: float,
        is_retry: bool,
        *,
        gen: int = 0,
        epoch: Optional[int] = None,
    ) -> bool:
        if epoch is not None:
            with self._lock:
                if epoch != self._vol_epoch:
                    return False
        seq = self._send_frame(
            codec.MSG_DSP_SET_VOLUME,
            codec.pack_set_volume(*vol),
            codec.FLAG_WANT_ACK,
        )
        if seq is None:
            return False
        with self._lock:
            if epoch is not None and epoch != self._vol_epoch:
                # Discard won the race after the write; do not arm retry state.
                return False
            self._vol_waiting_ack = True
            self._vol_seq = seq
            self._vol_sent_at = now
            self._vol_last_tx_at = now
            self._vol_inflight = vol
            self._vol_inflight_gen = int(gen)
            if is_retry:
                self._vol_attempts += 1
            else:
                self._vol_attempts = 1
        return True

    def _tick_subscription(self, now: float) -> None:
        if not self._subscription_ready():
            return
        with self._lock:
            send_once = self._sub_send_once
            if send_once:
                self._sub_send_once = False
        if send_once:
            # Includes DSP_SUBSCRIBE(0, 0) when the user clears the subscription.
            self._send_subscribe(now)
            return

        if not self._want_subscription():
            return

        # Watchdog: subscribed but meters silent for 2 s → subscribe again.
        # Short 0.5–1.3 s gaps are known (D-094); 2 s is past that window.
        if self._sub_confirmed and self._last_meters_at > 0.0:
            if now - self._last_meters_at >= METERS_WATCHDOG_S and not self._sub_waiting_ack:
                self._sub_confirmed = False
                self._sub_acked = False
                self._sub_next_at = now
                self._send_subscribe(now)
                return

        if self._sub_confirmed:
            return

        if self._sub_waiting_ack:
            if now - self._sub_ack_since >= ACK_TIMEOUT_S:
                self._sub_waiting_ack = False
                # Schedule next try with backoff already set in _send_subscribe.
                if now >= self._sub_next_at:
                    self._send_subscribe(now)
            return

        if self._sub_acked:
            # Waiting for first meters after ACK OK; retry with backoff.
            if now - self._sub_acked_at >= METERS_WATCHDOG_S:
                self._sub_acked = False
                if now >= self._sub_next_at:
                    self._send_subscribe(now)
            return

        if now >= self._sub_next_at:
            self._send_subscribe(now)

    def _handle_frame(self, f: codec.Frame) -> None:
        # The v1.0 handshake runs first (§1.1): it owns PING/PROTOCOL_INFO/
        # DEVICE_INFO/SESSION_OPEN and their ACKs until the link is agreed.
        if self._preset_job == "upload" and self._upload.on_frame(f, self._clock()):
            return
        if self._conn is not None:
            try:
                consumed = self._conn.on_frame(f, self._clock())
            except Exception:  # pragma: no cover - the session is total, but be safe
                log.exception("connection session failed; dropping it for this session")
                self._conn.stop()
                consumed = False
            if consumed:
                # The handshake consumes the PONG it waits for, so report it here
                # to keep ``on_pong``/``note_pong`` behaving as they did without it.
                if f.type == codec.MSG_PONG and not (f.flags & codec.FLAG_IS_ACK):
                    self._report_pong(f)
                return

        # The v0.1 model session sees every remaining frame and says whether it
        # used it — ACKs included, because GET_CAPS/GET_DESC/GET_STATE ask for one.
        # Everything it does not claim keeps its v0 handling below.
        if self._model is not None:
            try:
                if self._model.on_frame(f, self._clock()):
                    return
            except Exception:  # pragma: no cover - the session is total, but be safe
                log.exception("model session failed; dropping it for this session")
                self._model.stop()

        if f.flags & codec.FLAG_IS_ACK:
            self._handle_ack(f)
            return

        if (f.type == 0xCE and self.line_available()
                and self.line.receive(f.seq, f.payload, self._clock())):
            return
        if f.type == codec.MSG_PONG:
            self._report_pong(f)
        elif f.type == proto_v1.MSG_BYPASS_STATE:
            if self._device_read_active and self._device_read_kind == "bypass":
                self._emit_bypass_state(f.payload)
                self._finish_device_read()
            elif self._bypass_read_wanted:
                self._dispatch_bypass_state(f.payload)
            elif self._accept_device_state_push():
                self._dispatch_bypass_state(f.payload)
        elif f.type == codec.MSG_DSP_VOLUME:
            v = self._unpack_volume_payload(f.payload)
            if v:
                if self._device_read_active and self._device_read_kind == "volume":
                    self._safe_cb("on_volume", v)
                    self._finish_device_read()
                elif self._accept_device_state_push():
                    self._safe_cb("on_volume", v)
        elif f.type == codec.MSG_DSP_METERS:
            now = self._clock()
            self._sub_confirmed = True
            self._sub_acked = False
            self._sub_waiting_ack = False
            self._last_meters_at = now
            m = self._decode_meters(f.payload)
            if m:
                self._safe_cb("on_meters", m)
        elif f.type == proto_v1.MSG_METER_DESC:
            self._meter_reader.on_frame(f)
        elif f.type == proto_v1.MSG_PRESET_LIST:
            if self._preset_job == "list" and f.payload[:2] == bytes(2):
                try:
                    self._preset_metadata = rc5.metadata(f.payload)
                except ValueError:
                    self._fail_preset_job("invalid preset metadata")
                    return
            self._preset_list_reader.on_frame(f)
        elif f.type == proto_v1.MSG_PRESET_DATA:
            if self._preset_content_reader is not None:
                self._preset_content_reader.on_frame(f)
        elif f.type == codec.MSG_EVENT:
            if f.payload[:1] == b"K":
                try:
                    report = rc5.event(f.payload)
                except ValueError:
                    return
                if report["phase"] in (3, 4):
                    self._preset_slot_states.pop(report["preset_id"], None)
                if report["operation"] != 2:
                    self._safe_cb("on_device_presets", {"kind": "storage", **report})
                return
            ev = self._unpack_event_dict(f.payload)
            if ev:
                now = self._clock()
                self._note_preset_event(ev, now)
                if ev.get("code") == proto_v1.EVT_STATE_RESYNC:
                    self._on_state_resync(now)
                self._safe_cb("on_event", ev)
                if ev.get("code") == codec.EVT_BOOTED:
                    self._on_booted()
        elif f.type == codec.MSG_LOG:
            lg = self._unpack_log_dict(f.payload)
            if lg:
                self._safe_cb("on_log", lg)
        elif f.type == 0xC7:
            self._accept_scope(f)
            self._accept_spectrum(f)
        elif f.type == proto_v1.MSG_EQ_CURVE:
            gate_ok, reason = self._eq_curve_gate()
            slot = self._eq_request_slot()
            self._eq_curve.on_eq_curve(
                f.payload,
                self._clock(),
                gate_ok=gate_ok,
                gate_reason=reason,
                expected_slot=slot,
            )
        elif f.type == proto_v1.MSG_LOAD:
            # Gate at receive, not only at the last poll tick. No seq match:
            # 0xC8 is a snapshot, not the ACK of GET_LOAD.
            gate_ok, reason = self._load_poll_gate()
            self._load_poller.on_load(
                f.payload, self._clock(), gate_ok=gate_ok, gate_reason=reason,
            )
        elif f.type == proto_v1.MSG_BLOCK_DESC:
            if self._block_read_slot is not None:
                self._accept_block_readback(f.payload)
            elif self._block_reader.active:
                done = self._block_reader.on_frame(f.payload)
                if done and self._block_reader.catalog is not None:
                    self._emit_block_catalog(self._block_reader.catalog)
                elif self._block_reader.active:
                    self._block_read_deadline = self._clock() + METER_LIST_TIMEOUT_S
                    self._block_reader.request()
        elif f.type == proto_v1.MSG_BLOCK_EVENT:
            self._on_block_event_frame(f.payload)
        elif f.type == codec.MSG_DSP_STATE and self._param_read_index is not None:
            self._accept_param_readback(f.payload)
        elif f.type == proto_v1.MSG_PARAM:
            self._on_param_frame(f.payload)

    @staticmethod
    def _unpack_log_dict(payload: bytes) -> Optional[dict]:
        """v1.0 carries the text in TLV 0x20; a v0 module used 0x31."""
        try:
            frame = proto_v1.decode_log(payload)
        except proto_v1.ProtoDecodeError:
            return codec.unpack_log(payload)
        return {"level": frame.level_name, "text": frame.text}

    def _unpack_event_dict(self, payload: bytes) -> Optional[dict]:
        if self._link_ready:
            try:
                ev = proto_v1.decode_event(payload)
            except proto_v1.ProtoDecodeError:
                return codec.unpack_event(payload)
            out: dict = {"code": ev.code, "name": ev.name}
            if ev.rate_hz is not None:
                out["rate_hz"] = ev.rate_hz
            if ev.slot_bits is not None:
                out["slot_bits"] = ev.slot_bits
            if ev.state_revision is not None:
                out["state_revision"] = ev.state_revision
            if ev.resync_reason is not None:
                out["resync_reason"] = ev.resync_reason
            if ev.preset_id is not None:
                out["preset_id"] = device_presets.preset_id_hex(ev.preset_id)
            if ev.skipped is not None:
                out["skipped"] = ev.skipped
            return out
        return codec.unpack_event(payload)

    def _decode_meters(self, payload: bytes) -> Optional[dict]:
        """Decode METERS into the dict the bridge consumes, v1.0 aware.

        Bit 0 is the same ``i16 x4`` in v0 and v1.0, so the levels path is shared.
        Bits 5 and 6 only exist in v1.0 and only decode once the meter list is
        known (19), which is why the block part is named through the book.
        """
        try:
            frame = proto_v1.decode_meters(payload)
        except proto_v1.ProtoDecodeError:
            # A v0 module may send a shape v1.0 rejects; keep the v0 reader for it.
            return codec.unpack_meters(payload)

        out = {"mask": frame.streams_mask}
        if frame.peak_l is not None:
            out["out_peak_db"] = [
                None if frame.peak_l <= proto_v1.SILENCE_CDB else frame.peak_l / 100.0,
                None if frame.peak_r <= proto_v1.SILENCE_CDB else frame.peak_r / 100.0,
            ]
            out["out_rms_db"] = [
                None if frame.rms_l <= proto_v1.SILENCE_CDB else frame.rms_l / 100.0,
                None if frame.rms_r <= proto_v1.SILENCE_CDB else frame.rms_r / 100.0,
            ]
        if frame.block:
            named = self._named_meters(frame)
            if named:
                out.update(named)
        return out

    def _report_pong(self, f: codec.Frame) -> None:
        """One PONG, reported exactly as the non-handshake path reports it."""
        p = codec.unpack_pong(f.payload)
        if not p:
            return
        if self._model is not None:
            self._model.note_pong(p[0])
        self._safe_cb("on_pong", {"proto": p[0], "fw": f"{p[1]}.{p[2]}.{p[3]}"})

    def _on_booted(self) -> None:
        # Module restarted this connection: drop any queued volume and start over.
        self._discard_volume()
        self.drop_param_writes()
        self.drop_block_writes()
        self.drop_bypass_writes()
        self._stop_block_desc_read()
        self._reset_load_poll()
        self._reset_eq_curve()
        self._reset_subscription_state()
        # §19: meter numbers are per-session, so a reboot invalidates the list
        # the same way it invalidates parameter numbering (D-103).
        self._stop_meter_list_read()
        self._reset_device_state()
        self._reset_preset_ops()
        now = self._clock()
        # BOOTED discards the whole v0.1 model: its numbering is gone (§3.2, D-103).
        if self._conn_enabled and self._conn is not None:
            # The v1.0 path starts again from PING (§1.1, §2.1: BOOTED may even
            # arrive before the first handshake finishes). Nothing is sent from
            # here: the meter list and the subscription come back through the
            # readiness gates once the new link and model exist, and the old
            # model is only discarded — a second pass would carry the numbering
            # of the connection that just ended.
            self._reset_readiness()
            self._device_state_done = False
            if self._model is not None:
                self._model.stop()
            self._conn_fell_back = False
            self._conn.reset(now, "EVENT BOOTED")
            return
        self._start_meter_list_read()
        if self._want_subscription():
            self._send_subscribe(now)
        if self._model is not None:
            self._model.reset(now, "EVENT BOOTED")

    def _handle_ack(self, f: codec.Frame) -> None:
        ack = codec.unpack_ack(f.payload)
        if ack is None:
            return
        for_seq, result = ack
        if self.line.ack(for_seq, result):
            return

        if self._param_read_seq is not None and for_seq == self._param_read_seq:
            if result != codec.ACK_OK:
                self._param_read_seq = None
                if self._param_read_tries >= 3:
                    self._abort_param_readback("unconfirmed")
            return

        if self._block_read_seq is not None and for_seq == self._block_read_seq:
            if result != codec.ACK_OK:
                self._block_read_seq = None
                if self._block_read_tries >= 3:
                    self._abort_block_readback("unconfirmed")
            return

        if self._preset_read_seq is not None and for_seq == self._preset_read_seq:
            self._preset_read_seq = None
            if result == proto_v1.AckResult.CONFLICT and self._preset_job in ("apply", "store"):
                self._refresh_after_preset_apply(self._clock())
            if self._preset_job == "store":
                legacy = self._store_frame[0] == 0x57
                if legacy and result == codec.ACK_BUSY and self._store_retry < 5:
                    self._store_retry += 1
                    self._store_after = self._clock() + 1
                    self._preset_deadline = 0
                    return
                token = self._store_token
                self._clear_preset_job()
                self._safe_cb("on_device_presets", dict(kind="store_ack", result=result,
                                                       request_id=token, legacy=legacy))
                return
            if result != codec.ACK_OK:
                self._fail_preset_job(
                    proto_v1.AckResult(result).name if result in proto_v1.AckResult._value2member_map_ else str(result)
                )
                return
            if self._preset_job == "apply":
                now = self._clock()
                self._preset_apply_ack = True
                self._preset_deadline = 0.0
                self._preset_attempts = 0
                self._preset_apply_deadline = now + PRESET_APPLY_EVENT_TIMEOUT_S
                self._safe_cb("on_device_presets", {
                    "kind": "apply_ack",
                    "id": device_presets.preset_id_hex(self._preset_apply_id)
                    if self._preset_apply_id else "",
                })
                self._maybe_finish_preset_apply(now)
            return
        if self._meter_read_seq is not None and for_seq == self._meter_read_seq \
                and result in (codec.ACK_UNSUPPORTED, codec.ACK_FAILED,
                               codec.ACK_BAD_ARG):
            # §19: a build without METER_DESC answers the unknown type this way.
            # There is no list to read, so the read stops without a warning and
            # the levels subscription stays as it was.
            self._meter_read_seq = None
            self._meter_read_wanted = False
            self._meter_reader.stop()
            self._meter_list_phase_done()
            return
        if self._device_read_seq is not None and for_seq == self._device_read_seq:
            self._device_read_seq = None
            if result != codec.ACK_OK:
                if (
                    self._device_read_kind == "bypass"
                    and result == codec.ACK_UNSUPPORTED
                ):
                    self._report_bypass_unavailable()
                elif self._device_read_kind == "volume":
                    self._safe_cb("on_error", {
                        "kind": "volume_read",
                        "detail": codec.ACK_NAMES.get(result, str(result)),
                    })
                else:
                    self._safe_cb("on_error", {
                        "kind": f"{self._device_read_kind}_read",
                        "detail": codec.ACK_NAMES.get(result, str(result)),
                    })
                self._finish_device_read(failed=True)
            return
        if self._sub_waiting_ack and for_seq == self._sub_seq:
            self._sub_waiting_ack = False
            if result == codec.ACK_OK:
                self._sub_acked = True
                self._sub_acked_at = self._clock()
            else:
                self._safe_cb("on_error", {
                    "kind": "ack",
                    "msg": "DSP_SUBSCRIBE",
                    "seq": for_seq,
                    "result": result,
                    "result_name": codec.ACK_NAMES.get(result, str(result)),
                })
            return

        if self._block_reader.active and self._block_reader._waiting_seq is not None:
            if int(for_seq) & 0xFF == int(self._block_reader._waiting_seq):
                if self._block_reader.on_ack(for_seq, result):
                    if result != codec.ACK_OK:
                        self._stop_block_desc_read()
                        self._safe_cb("on_blocks", None)
                return

        if self._blocks.note_ack(for_seq, result, self._clock()):
            return

        if self._bypass.note_ack(for_seq, result, self._clock()):
            return

        if self._params.note_ack(for_seq, result, self._clock()):
            return

        if self._vol_waiting_ack and for_seq == self._vol_seq:
            with self._lock:
                self._vol_waiting_ack = False
                sent = self._vol_inflight
                sent_gen = self._vol_inflight_gen
                self._vol_inflight = None
                self._vol_inflight_gen = 0
                self._vol_attempts = 0
            if result == codec.ACK_OK:
                if sent is not None:
                    self._safe_cb("on_volume_ack", {
                        "ok": True,
                        "volume": sent,
                        "gen": sent_gen,
                        "result": result,
                    })
            else:
                self._safe_cb("on_error", {
                    "kind": "ack",
                    "msg": "DSP_SET_VOLUME",
                    "seq": for_seq,
                    "result": result,
                    "result_name": codec.ACK_NAMES.get(result, str(result)),
                    "volume": sent,
                    "gen": sent_gen,
                })
                if sent is not None:
                    self._safe_cb("on_volume_ack", {
                        "ok": False,
                        "volume": sent,
                        "gen": sent_gen,
                        "result": result,
                    })
            return


class ConsoleLogReader:
    """Optional read-only reader for COM6 engineering logs (dtr=False, rts=False)."""

    def __init__(self, on_line: Callable[[str], None]) -> None:
        self._on_line = on_line
        self._stop = threading.Event()
        self._thread: Optional[threading.Thread] = None

    def start(self, port: str, baud: int = 115200) -> None:
        self.stop()
        self._stop.clear()
        self._thread = threading.Thread(
            target=self._run, args=(port, baud), name="pult-com6-log", daemon=True
        )
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        if self._thread is not None:
            self._thread.join(timeout=1.0)
            self._thread = None

    def _run(self, port: str, baud: int) -> None:
        ser: Optional[serial.Serial] = None
        buf = bytearray()
        try:
            ser = serial.Serial()
            ser.port = port
            ser.baudrate = baud
            ser.timeout = 0.05
            ser.dtr = False
            ser.rts = False
            ser.open()
            while not self._stop.is_set():
                chunk = ser.read(256)
                if not chunk:
                    continue
                buf.extend(chunk)
                while b"\n" in buf:
                    line, _, rest = buf.partition(b"\n")
                    buf = bytearray(rest)
                    text = line.rstrip(b"\r").decode("utf-8", errors="replace")
                    if text:
                        try:
                            self._on_line(text)
                        except Exception:
                            log.exception("ConsoleLogReader on_line callback failed")
        except (serial.SerialException, OSError):
            pass
        finally:
            if ser is not None:
                try:
                    ser.close()
                except Exception:
                    pass
