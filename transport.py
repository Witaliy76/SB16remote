"""Serial transport for SB16 (COM native USB + optional read-only COM6 log)."""

from __future__ import annotations

from dataclasses import dataclass
import hashlib
import logging
import socket
import threading
import time
from typing import Callable, List, Optional, Protocol

import serial
from serial.tools import list_ports

import codec
import connection_session as conn
import meters as meters_registry
import model_session as ms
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
    ) -> None:
        self._cb = callbacks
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
        self._model_ready = False
        self._can_write = True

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
        self._reset_subscription_state()
        self._reset_readiness()
        self._stop_meter_list_read()
        self._reset_device_state()
        self._stop_model_session()
        if notify and was:
            self._safe_cb("on_connection", False, self._port_pref or "")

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
        # §2.2: an Observer may read and receive meters, nothing else.
        self._can_write = bool(getattr(link, "can_write", True))
        self._safe_cb("on_link", link)
        # §1.1 steps 5-7 (CAPS/DESC/STATE) come after the session is agreed.
        self._start_model_session()
        if not self._model_enabled:
            self._set_model_ready()

    # ---- readiness gates (serial thread only) ----------------------------

    def _reset_readiness(self) -> None:
        self._link_ready = False
        self._model_ready = False
        self._can_write = True

    def _set_model_ready(self) -> None:
        """The model read is resolved (done, or known to be v0): traffic may start.

        On a v1 link the meter list is read next (§19) and the subscription waits
        for it, because a BLOCK_METERS tail needs the numbers it declares.
        """
        if self._model_ready:
            return
        self._model_ready = True
        self._capture_dsp_caps()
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

    def _meter_desc_advertised(self) -> bool:
        if self._dsp_caps is None:
            return False
        return self._dsp_caps.has(proto_v1.FEAT_METER_DESC)

    def _reset_device_state(self) -> None:
        self._dsp_caps = None
        self._device_state_armed = False
        self._device_state_done = True
        self._device_read_queue = []
        self._device_read_active = False
        self._device_read_kind = None
        self._device_read_seq = None
        self._device_read_deadline = 0.0
        self._device_read_attempts = 0
        self._bypass_unavailable_sent = False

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

    def _emit_bypass_state(self, payload: bytes) -> None:
        try:
            st = proto_v1.decode_bypass_state(payload)
        except proto_v1.ProtoDecodeError:
            return
        self._bypass_unavailable_sent = True
        self._safe_cb("on_bypass", {
            "available": True,
            "on": int(st.on),
            "transitioning": int(st.transitioning),
            "state_revision": int(st.state_revision),
            "origin_session_id": int(st.origin_session_id),
        })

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
                    if rec.meter_id in meters_registry.BY_ID]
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

        if f.type == codec.MSG_PONG:
            self._report_pong(f)
        elif f.type == proto_v1.MSG_BYPASS_STATE:
            if self._device_read_active and self._device_read_kind == "bypass":
                self._emit_bypass_state(f.payload)
                self._finish_device_read()
            elif self._accept_device_state_push():
                self._emit_bypass_state(f.payload)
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
        elif f.type == codec.MSG_EVENT:
            ev = codec.unpack_event(f.payload)
            if ev:
                self._safe_cb("on_event", ev)
                if ev.get("code") == codec.EVT_BOOTED:
                    self._on_booted()
        elif f.type == codec.MSG_LOG:
            lg = codec.unpack_log(f.payload)
            if lg:
                self._safe_cb("on_log", lg)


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
        self._reset_subscription_state()
        # §19: meter numbers are per-session, so a reboot invalidates the list
        # the same way it invalidates parameter numbering (D-103).
        self._stop_meter_list_read()
        self._reset_device_state()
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
