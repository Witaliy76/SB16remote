"""Section 1 (PR 430). No serial or file access from the web UI."""
import struct
import subprocess
import threading
import time
import zlib
from pathlib import Path

CAP = 1 << 29
READ = (1, 2, 8, 10, 11)
INFO = ("signals noise bass low high fmin fmax seconds timeout cutmin cutmax slope "
        "count hzmin hzmax floor boost qmin qmax profiles size version rate")
STATE = "mode reason flags active signal channels inverted level freq left"


def record(p):
    buf = bytearray(80)
    name = p["name"].encode("utf8")
    rows = p["rows"]
    if len(name) > 31 or len(rows) > 5 or p["id"] not in range(3):
        raise ValueError
    struct.pack_into("<BBBBIBBH", buf, 0, 1, p["id"], p["flags"], 1,
                     int(time.time()), p["slope"], len(rows), p["cut"])
    for i, row in enumerate(rows):
        struct.pack_into("<HhH", buf, 12 + i*6, *row)
    buf[46] = len(name)
    buf[47:47+len(name)] = name
    return bytes(buf) + struct.pack("<I", zlib.crc32(buf))


def request(a, d):
    prefix = bytes([1, a])
    if a in (1, 2, 6, 8, 10):
        return prefix
    if a in (11, 12, 15, 17):
        if d not in range(2 if a == 17 else 3):
            raise ValueError
        return prefix + bytes([d])
    if a == 16:
        name = d.encode("utf8")
        if not 0 < len(name) <= 31:
            raise ValueError
        return prefix + name
    session = struct.pack("<H", d["session"])
    if a in (13, 14):
        return prefix + session + record(d["profile"])
    fmt = {3:"", 4:"BBBhH", 5:"hH", 7:"", 9:"B"}[a]
    return prefix + session + struct.pack("<"+fmt, *d.get("args", []))


def decode(a, b):
    if a == 1:
        return dict(zip(INFO.split(), struct.unpack_from("<BhhhhHHBHHHBBHHhhHHBBBI", b)))
    if a == 2:
        return struct.unpack_from("<H", b)[0]
    if a == 8:
        return dict(zip(STATE.split(), struct.unpack_from("<7BhHB", b)))
    if a == 10:
        rows = []
        offset = 2
        for _ in range(b[1]):
            size = b[offset]
            end = offset+1+size
            if size < 7 or end > len(b):
                raise ValueError
            rows.append(dict(id=b[offset+1], flags=b[offset+2],
                             name=b[offset+8:end].decode()))
            offset = end
        return rows
    if a == 11:
        if (len(b)<84 or b[0]!=1 or b[9]>5 or b[46]>31
                or zlib.crc32(b[:80]) != struct.unpack_from("<I", b, 80)[0]):
            raise ValueError
        return dict(id=b[1], flags=b[2], slope=b[8], cut=struct.unpack_from("<H", b, 10)[0],
                    rows=[struct.unpack_from("<HhH", b, 12+i*6) for i in range(b[9])],
                    name=b[47:47+b[46]].decode())
    return True


class Channel:
    """One outstanding transaction. Never resend an unconfirmed write."""
    def __init__(self):
        self.lock = threading.Lock()
        self.job = None

    def finish(self, code, data=b""):
        job = self.job
        self.job = None
        if job:
            job["result"] = (code, data)
            job["done"].set()

    def reset(self):
        with self.lock:
            self.finish(-1)

    def exchange(self, payload):
        job = dict(payload=payload, done=threading.Event(), seq=None)
        with self.lock:
            if self.job:
                return 2, b""
            self.job = job
        job["done"].wait(4 if payload[1]==14 else 0.85)
        with self.lock:
            if self.job is job:
                self.finish(-1)
        return job["result"]

    def tick(self, send, writable):
        with self.lock:
            job = self.job
            if not job or job["seq"] is not None:
                return
            a = job["payload"][1]
            if not writable and a not in (1, 6, 8, 10, 11):
                self.finish(3)
                return
            job["seq"] = send(0x5F, job["payload"], 1)
            if job["seq"] is None:
                self.finish(-1)

    def ack(self, seq, code):
        with self.lock:
            if not self.job or self.job["seq"] != seq:
                return False
            if code or self.job["payload"][1] not in READ:
                self.finish(code)
            return True

    def receive(self, seq, payload):
        with self.lock:
            if (self.job and self.job["seq"] == seq
                    and self.job["payload"][1] in READ
                    and payload[:3] == self.job["payload"][:2]+bytes([1])):
                self.finish(0, payload[3:])


class Simulator:
    """Local line-buffered calib_sim supplied explicitly by CLI, demo only."""
    def __init__(self, path):
        self.proc = subprocess.Popen([str(Path(path).resolve(strict=True))],
                                     stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                     text=True, creationflags=getattr(subprocess,"CREATE_NO_WINDOW",0))
        # Refuse a buffered simulator instead of blocking the first UI call.
        timer = threading.Timer(5, self.proc.terminate)
        timer.start()
        try:
            self.line("run 0")
        except OSError as exc:
            self.proc.terminate()
            self.proc.wait()
            raise RuntimeError("calib_sim needs line-buffered stdout") from exc
        finally:
            timer.cancel()
        self.now = time.monotonic()
        self.lock = threading.Lock()

    def line(self, command):
        self.proc.stdin.write(command+"\n")
        self.proc.stdin.flush()
        result = []
        for line in self.proc.stdout:
            if "power=" in line:
                return result
            result.append(line.strip())
        raise OSError("calib_sim exited")

    def exchange(self, payload):
        with self.lock:
            now = time.monotonic()
            self.line("run "+str(min(65000, int(1000*(now-self.now)))))
            self.now = now
            lines = self.line(payload.hex(" ")+"\nrun 0")
            if any("after the write" in x for x in lines):
                lines += self.line("run 500")
            for line in lines:
                if line.startswith("answer CE "):
                    data = bytes.fromhex(line[10:])
                    if data[:3] == payload[:2]+bytes([1]):
                        return 0,data[3:]
                if "late ack " in line:
                    return int(line.split("late ack ")[1].split()[0]),b""
                if line.startswith("ack "):
                    rc = int(line.split()[1])
                    if rc or payload[1] not in READ:
                        return rc,b""
            return -1,b""

    def close(self):
        self.proc.terminate()
        self.proc.wait()
        self.proc.stdin.close()
        self.proc.stdout.close()


def execute(channel, action, data):
    try:
        code, raw = channel.exchange(request(action, data))
        return dict(code=code, value=None if code else decode(action, raw))
    except (OSError, ValueError, TypeError, IndexError, KeyError, struct.error, AttributeError):
        return dict(code=-1)
