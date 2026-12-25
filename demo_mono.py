"""D-165 synthetic v1 device. Run python demo_mono.py (no serial device)."""
import math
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


class MonoDemo(demo_module.FakeModule):
    def __init__(self, **kwargs):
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
        corr = math.sin(self._meter_phase)
        values = {"mono.corr": corr, "mono.loss_db": -3 + 2 * corr,
                  "mono.flipped": float(polarity == 2 or (polarity == 1 and corr < 0))}
        return pairs + tuple(proto_v1.MeterPair(
            index=r.index, bits=demo_module._f32_bits(
                float("nan") if self._silence else values[r.meter_id]))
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
    app.main(["--demo", "--v1", "--volume-on-subscribe"])
