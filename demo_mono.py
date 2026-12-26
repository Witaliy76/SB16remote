"""D-165 synthetic v1 device. Run python demo_mono.py (no serial device)."""
import math
import time
from unittest.mock import patch

import codec
import bridge
import demo_chain
import demo_module
import meters
import proto_v1

MONO = ("mono", "dfe.mono", (
    demo_chain.D("mode", 3, 0, 0, 3, 0, 1, "", "Mono", False, 0,
                 ("Stereo", "Mono", "Mono L", "Mono R")),
    demo_chain.D("polarity", 3, 0, 0, 2, 1, 1, "", "Mono", False, 0,
                 ("Normal", "Auto", "Invert R")),
))
# Example ranges and synthetic values are for this demo only.
EXTRA = (
    meters.PublishedMeter("mono.corr", proto_v1.METER_KIND_COMMON, "", -1, 1, "Correlation"),
    meters.PublishedMeter("mono.loss_db", proto_v1.METER_KIND_COMMON, "dB", -60, 0, "Mono loss"),
    meters.PublishedMeter("mono.flipped", proto_v1.METER_KIND_FLAG, "", 0, 1, "R inverted"),
)


class InputDemo:
    """Synthetic input for UI checks. Not a sample-accurate emulator of DSP."""
    def __init__(self):
        self.energy = [0., 0., 0.]
        self.elapsed = self.hold = 0.
        self.reverse = False
        self.last = None
        self.frame = None

    def advance(self, now, silent, mode, polarity):
        dt = 0 if self.last is None else max(0, min(.1, now - self.last))
        self.last = now
        self.elapsed += dt
        # Coherent, wide, inverted, wide. Points are always BEFORE polarity.
        t = self.elapsed % 22
        rho = 1 if t < 2 else (-1 if 8 <= t < 15 else .48 + .22 * math.sin(t))
        pairs = []
        for i in range(64):
            p = 2 * math.pi * (i / 64 + self.elapsed)
            l = .38 * math.sin(3*p) + .21 * math.cos(8*p)
            side = .38 * math.sin(7*p) + .21 * math.cos(11*p)
            r = rho*l + math.sqrt(1-rho*rho)*side
            pairs.append((0,0) if silent else (round(l*32768),round(r*32768)))
        self.frame = (now, [v for pair in pairs for v in pair])
        ll, rr, lr = [sum(pair[a]*pair[b] for pair in pairs)/(64*32768**2)
                      for a,b in ((0,0),(1,1),(0,1))]
        return self.measure(ll, rr, lr, dt, mode, polarity)

    def measure(self, ll, rr, lr, dt, mode, polarity):
        alpha = -math.expm1(-dt/.5)
        for i, power in enumerate((ll,rr,lr)):
            self.energy[i] += alpha*(power-self.energy[i])
        a,b,c = self.energy
        if max(a,b) <= 1e-7:
            corr, loss = 1., 0.
        else:
            corr = 0. if min(a,b)<=1e-7 else max(-1.,min(1., c/math.sqrt(a*b)))
            loss = 10*math.log10(max(1e-6,(a+b+2*c)/(2*(a+b))))
        if min(a,b) > 1e-7:
            change = corr >= -.5 if self.reverse else corr <= -.9
            self.hold = self.hold + dt if change else 0.
            if self.hold >= 3:
                self.reverse = not self.reverse
                self.hold = 0.
        flip = polarity == 2 or (polarity == 1 and mode == 1 and self.reverse)
        return {"mono.corr":corr, "mono.loss_db":loss, "mono.flipped":float(flip)}


class DemoBridge(bridge.PultBridge):
    """Local fixture only. Never transmits a SCOPE command."""
    _scope_caps = 1 << 25

    def get_state(self):
        state = super().get_state()
        if self.demo and isinstance(self._demo_module, MonoDemo):
            state["demo_scope_caps"] = self._scope_caps
        return state

    def demo_scope_pair(self):
        if not self.demo or not isinstance(self._demo_module, MonoDemo):
            return None
        frame = self._demo_module.signal.frame
        if frame and time.monotonic()-frame[0] < .5:
            return frame[1]
        return None


class MonoDemo(demo_module.FakeModule):
    def __init__(self, **kwargs):
        self.signal = InputDemo()
        slots = {name: i for i, name in enumerate(demo_chain.slot_names())}
        with patch.object(demo_module, "_METER_SLOTS", slots), patch.object(
                meters, "PUBLISHED_METERS", EXTRA + meters.PUBLISHED_METERS):
            super().__init__(**kwargs)

    _selected = b""

    def _handle_frame(self, f):
        if f.type == codec.MSG_DSP_SUBSCRIBE and len(f.payload) >= 9:
            self._selected = f.payload[8:]
        return super()._handle_frame(f)

    def _block_pairs(self):
        pairs = super()._block_pairs()
        polarity = next(self._values[p.index] for p in self._params
                        if p.param_id == "mono.polarity")
        mode = next(self._values[p.index] for p in self._params
                    if p.param_id == "mono.mode")
        values = self.signal.advance(time.monotonic(), self._silence, mode, polarity)
        return pairs + tuple(proto_v1.MeterPair(
            index=r.index, bits=demo_module._f32_bits(
                values[r.meter_id]))
            for r in self._meter_records if r.meter_id in values
            and r.index // 8 < len(self._selected)
            and self._selected[r.index // 8] & (1 << (r.index % 8)))


def enable():
    if "mono" not in demo_chain.slot_names():
        demo_chain.CHAIN = (MONO,) + demo_chain.CHAIN
    bridge.FakeModule = MonoDemo


if __name__ == "__main__":
    import app
    enable()
    app.PultBridge = DemoBridge
    app.main(["--demo", "--v1", "--volume-on-subscribe"])
