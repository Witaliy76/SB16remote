"""I2S line, extension section 4. DSP_for_ESP docs/LINE_PROTOCOL.md.

The serial thread ticks it and feeds it frames; the UI thread only leaves a wish.
"""
import struct
import threading
import time
import codec

CAP = 1 << 31
SECTION = 4
LIST, STATE, REPAIR, CHECK = "list", 0, 1, 2
WIRE = ("NO", "OK", "UNSURE")
REPLY_S = 1.0       # a read
JOB_S = 4.0         # the module may be printing its log first
POLL_S = 1.0
STALE_S = 5.0
FAULT_S = 10.0
FIELDS = ("rate", "clk_good", "clk_bad", "clk_skip", "clk_last",
          "found", "fixed", "late", "skipped", "lost_steps")


def wire(value):
    return WIRE[value] if value < len(WIRE) else "UNSURE"


def parse_state(data):
    if len(data) < 48 or data[2] != 1:
        return None
    state = dict(zip(FIELDS, struct.unpack_from("<4Ii5I", data, 8)))
    state.update(repair=bool(data[3] & 1), working=bool(data[3] & 2), delay=data[4],
                 bclk=wire(data[5]), lrck=wire(data[6]))
    return state


class LineControl:
    def __init__(self):
        self.lock = threading.Lock()
        self.reset()

    def reset(self):
        with self.lock:
            self.supported = None      # None: the list was not read yet
            self.tries = 0
            self.flight = None         # action, seq, deadline
            self.wish = None           # action, value
            self.next_at = 0.0
            self.state = None
            self.at = 0.0
            self.wires = None
            self.error = ""
            self.last_bad = None
            self.fault_until = self.flash_until = 0.0

    def ask(self, action, value=None):
        """UI thread. One wish at a time, never queued behind another."""
        with self.lock:
            if not self.supported or self._pending():
                return False
            self.wish = (action, value)
            self.error = ""
            if action == CHECK:
                self.wires = None
            return True

    def _pending(self):
        if self.wish:
            return self.wish[0]
        return self.flight[0] if self.flight and self.flight[0] in (REPAIR, CHECK) else None

    def tick(self, now, send, writable):
        with self.lock:
            if self.flight and now >= self.flight[2]:
                action, self.flight = self.flight[0], None
                if action in (REPAIR, CHECK):
                    self.error = "timeout"
                    self.next_at = 0.0
                elif action == LIST:
                    self.tries += 1
                    if self.tries >= 3:
                        self.supported = False
            if self.flight or send is None or self.supported is False:
                return
            if self.supported is None:
                action, payload, wait = LIST, bytes(2), REPLY_S
            elif self.wish:
                (action, value), self.wish = self.wish, None
                if not writable:
                    self.error = "denied"
                    return
                payload = bytes((SECTION, action)) + (bytes((int(value),)) if action == REPAIR else b"")
                wait = JOB_S
            elif now >= self.next_at:
                action, payload, wait = STATE, bytes((SECTION, STATE)), REPLY_S
                self.next_at = now + POLL_S
            else:
                return
            seq = send(0x5F, payload, codec.FLAG_WANT_ACK if action in (REPAIR, CHECK) else 0)
            if seq is None:
                if action in (REPAIR, CHECK):
                    self.error = "timeout"
                return
            self.flight = (action, seq, now + wait)

    def ack(self, seq, result):
        with self.lock:
            if not self.flight or self.flight[1] != seq:
                return False
            if result:
                action, self.flight = self.flight[0], None
                if action == LIST:
                    self.supported = False
                elif action != STATE:
                    self.error = "busy" if result == codec.ACK_BUSY else "failed"
            return True

    def receive(self, seq, data, now):
        """True when the frame was for us."""
        if len(data) < 3 or data[0] not in (0, SECTION):
            return False
        with self.lock:
            if not self.flight or self.flight[1] != seq or data[2] != 1:
                return True
            action = self.flight[0]
            if data[:2] != (bytes(2) if action == LIST else bytes((SECTION, action))):
                return True
            self.flight = None
            if action == LIST:
                self.supported = len(data) >= 4 and SECTION in data[4:4 + data[3]]
            elif action == STATE:
                self._state(parse_state(data), now)
            elif action == REPAIR:
                if len(data) < 5 or data[3]:
                    self.error = "failed"
                elif self.state:
                    self.state["repair"] = bool(data[4])
                self.next_at = 0.0
            elif len(data) >= 6:
                self.wires = dict(zip(("BCLK", "LRCK", "DIN"), map(wire, data[3:6])))
            else:
                self.error = "failed"
            return True

    def _state(self, new, now):
        if new is None:
            return
        old, self.state, self.at = self.state, new, now
        if not old or any(new[k] < old[k] for k in ("clk_good", "clk_bad", "found")):
            return
        if new["clk_bad"] > old["clk_bad"]:
            self.fault_until = now + FAULT_S
            self.last_bad = time.strftime("%H:%M:%S")
        if new["found"] > old["found"]:
            self.flash_until = now + 1.5

    def snapshot(self, now):
        """None: the module has no section 4, the console stays the source."""
        with self.lock:
            if not self.supported:
                return None
            view = dict(control=True, pending=self._pending(), error=self.error, wires=self.wires,
                        last_bad=self.last_bad, status="unknown")
            s = self.state
            if s is None or now - self.at > STALE_S:
                return view
            view.update(s)
            if "NO" in (s["bclk"], s["lrck"]):
                view["status"] = "missing"
            elif now < self.fault_until:
                view["status"] = "fault"
            elif now < self.flash_until:
                view["status"] = "click"
            elif s["bclk"] == s["lrck"] == "OK":
                view["status"] = "ok"
            return view
