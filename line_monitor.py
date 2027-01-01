"""Read-only I2S diagnostics. Calls are serialized by the bridge state lock."""
import re
import time

COUNTERS = ("clk_good", "clk_bad", "clk_skip", "found", "fixed", "late", "skipped", "lost_steps")
FPS = re.compile(r"(?<!\w)fps=(\d{1,10}(?:\.\d+)?)(?=\s|$|[,;])")
LINE = re.compile(r"\bline\s+clk_good=")


class LineMonitor:
    def __init__(self):
        self.reset()

    def reset(self):
        self.data = self.at = self.fps = self.fps_at = None
        self.last_bad = None
        self.fault = False
        self.flash_until = 0

    def feed(self, text, now):
        match = FPS.search(text)
        if match:
            self.fps, self.fps_at = float(match[1]), now
        start = LINE.search(text)
        if not start:
            return
        fields = dict(re.findall(r"\b(\w+)=([^\s,;]+)", text[start.start():]))
        if fields.get("repair") not in ("on", "off"):
            return
        if not all(re.fullmatch(r"[0-9]{1,20}", fields.get(k, "")) for k in COUNTERS):
            return
        data = {k: int(fields[k]) for k in COUNTERS}
        data["repair"] = fields["repair"] == "on"
        data["clk_last"] = fields.get("clk_last", "—")
        old = self.data
        if old and any(data[k] < old[k] for k in COUNTERS):
            old = None
            self.last_bad = None
            self.flash_until = 0
        self.fault = bool(old and data["clk_bad"] > old["clk_bad"])
        if self.fault:
            self.last_bad = time.strftime("%H:%M:%S")
        if old and data["found"] > old["found"]:
            self.flash_until = now + 1.5
        self.data, self.at = data, now

    def snapshot(self, now, connected):
        if not connected or self.at is None or now-self.at > 25:
            return {"status": "unknown"}
        fps = self.fps if self.fps_at is not None and now-self.fps_at <= 5 else None
        if fps is not None and fps <= 1000:
            status = "missing"
        elif self.fault:
            status = "fault"
        elif now < self.flash_until:
            status = "click"
        elif fps is None:
            status = "unknown"
        else:
            status = "ok"
        return dict(self.data, status=status, fps=fps, last_bad=self.last_bad)
