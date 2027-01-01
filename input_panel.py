"""Section 3, input_sim 0d5d424, also accepts a454bc4. Board configuration is read-only."""
import struct
import threading
import codec

CAP = 1 << 28
LIST, STATE, SELECT, BOARD = (1, 2, 3, 4)
KEYS = {LIST: "items", STATE: "state", BOARD: "board"}


def parse(data):
    if len(data) < 4 or data[0] != 3 or data[2] != 1:
        return None
    action = data[1]
    if action == STATE and len(data) >= 17:
        fields = "phase saved active target source reason failed failure rate bits flags"
        state = dict(zip(fields.split(), struct.unpack_from("<8BIBB", data, 3)))
        if len(data) >= 20:
            state["sck"], state["sck_ratio"] = struct.unpack_from("<BH", data, 17)
        return state
    if action == LIST:
        pos, rows, ids = 4, [], set()
        for _ in range(data[3]):
            if pos + 5 > len(data):
                return None
            size, number, flags, why, length = data[pos:pos+5]
            end = pos + 1 + size
            if end > len(data) or size < 4 + length or not number or number in ids:
                return None
            ids.add(number)
            rows.append(dict(id=number, flags=flags, why=why,
                             name=data[pos+5:pos+5+length].decode("utf8", "replace")))
            pos = end
        return rows
    if action == BOARD and len(data) >= 19:
        pos = 18 + data[17]
        if pos >= len(data) or len(data) < pos + 1 + 2 * data[pos]:
            return None
        keys = "scheme next origin error fn_a fn_b gpio bad format bits rate"
        board = dict(zip(keys.split(), struct.unpack_from("<10BI", data, 3)))
        board["name"] = data[18:pos].decode("utf8", "replace")
        end = pos + 1 + 2 * data[pos]
        board["pins"] = list(zip(data[pos+1:end:2], data[pos+2:end:2]))
        if len(data) >= end + 2:
            board["requires_sck"] = bool(data[end] & 1)
            board["held_gpio"] = data[end+1]
        return board
    return None


def allowed(view, number):
    state = view.get("state", {})
    return (type(number) is int and number != 3 and not view.get("pending")
            and state.get("phase") in (0, 5) and state.get("active") != number
            and any(row["id"] == number and row["flags"] & 1 and not row["why"]
                    for row in view.get("items", [])))


class Inputs:
    def __init__(self):
        self.lock = threading.Lock()
        self.reset()

    def reset(self):
        with self.lock:
            self.view = {}
            self.todo = [STATE, LIST, BOARD]
            self.flight = None
            self.retry = {}
            self.until = 0

    def snapshot(self):
        with self.lock:
            return dict(self.view)

    def resync(self):
        with self.lock:
            if STATE not in self.todo:
                self.todo.insert(0, STATE)
            self.retry[STATE] = 0

    def select(self, number, now):
        with self.lock:
            if not allowed(self.view, number):
                return False
            self.view.update(pending=number, error=0)
            self.until = now + 5
            self.todo.insert(0, SELECT)
            return True

    def tick(self, now, send, writable):
        with self.lock:
            if self.flight and now >= self.flight[2]:
                action = self.flight[0]
                self.flight = None
                if action == SELECT:
                    self.view.update(pending=0, error=5)
                    self.todo.insert(0, STATE)
                elif self.retry.get(action, 0) < 2:
                    self.retry[action] = self.retry.get(action, 0) + 1
                    self.todo.append(action)
                else:
                    self.view["error"] = 5
            if self.view.get("pending") and now >= self.until:
                self.view.update(pending=0, error=5)
                self.todo = [STATE] + [a for a in self.todo if a != SELECT]
            if self.flight or not self.todo or not send:
                return
            action = self.todo.pop(0)
            payload = bytes((3, action))
            if action == SELECT:
                number = self.view.get("pending")
                if not writable or not allowed(dict(self.view, pending=0), number):
                    self.view.update(pending=0, error=3)
                    return
                payload += bytes([number])
            seq = send(0x5F, payload, codec.FLAG_WANT_ACK if action == SELECT else 0)
            if seq is None:
                self.view.update(pending=0, error=5)
                return
            self.flight = (action, seq, now + 1)

    def ack(self, seq, result):
        with self.lock:
            if not self.flight or self.flight[1] != seq:
                return False
            action = self.flight[0]
            if result or action == SELECT:
                self.flight = None
                if result:
                    self.view.update(error=result, pending=0)
                elif STATE not in self.todo:
                    self.todo.insert(0, STATE)
            return True

    def receive(self, seq, payload):
        value = parse(payload)
        if value is None:
            return
        action = payload[1]
        with self.lock:
            if self.flight and self.flight[:2] == (action, seq):
                self.flight = None
                self.retry.pop(action, None)
            elif action != STATE:
                return
            self.view[KEYS[action]] = value
            if action == STATE and (value["phase"] in (1,2,3,4)
                                    or value["active"] == self.view.get("pending")):
                self.view.update(pending=0, error=0)


# Responses from input_sim a454bc4, universal wiring.
_RADIO, _BOARD, _STATE_R, _STATE_A, _ADC = (
    bytes.fromhex("030101030e0103000ad0a0d0b0d0b4d0b8d0be0a02050006d090d0a6d09f0703040203555342"),
    bytes.fromhex("030401020201000000000001000000000000160104020503060407050f06100708082609010a020b090c2f0d270e280f29102a110a120b130c171118121930"),
    bytes.fromhex("030201000101000200000044ac00001001"),
    bytes.fromhex("030201000202000200000080bb00002001"),
    bytes.fromhex("030101030e0101000ad0a0d0b0d0b4d0b8d0be0a02070006d090d0a6d09f0703040203555342"),
)


class Demo(Inputs):
    def __init__(self):
        super().__init__()
        self.view.update(items=parse(_RADIO), board=parse(_BOARD), state=parse(_STATE_R))

    def read(self, now):
        with self.lock:
            target = self.view.get("pending")
            if target and now >= self.until - 3:
                rows, state = (_ADC, _STATE_A) if target == 2 else (_RADIO, _STATE_R)
                self.view.update(items=parse(rows), state=parse(state), pending=0)
            return dict(self.view)
