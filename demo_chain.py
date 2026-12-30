"""Demo chain for the SB16 Pult fake module: the chain of firmware 0.2.0.

Generated ONCE from the block descriptor tables in this repository and
committed as data — the pult never reads the C sources at run time. Values
are copied, not invented; see SOURCES for the exact files and symbols.

What is here and why:

* `CHAIN`: `mono` (D-165/D-166) and then the five slots of the D-106 chain, in
  chain order; `CHAIN_NO_MONO`: the same without `mono`, i.e. firmware 0.1.1.
  Both end with the pseudo-slot
  `out` last (PROTOCOL.md §3.2: `slot` is the chain position, `out` counts);
* every parameter of every block, in the tables' own order, so the protocol
  index order is the block order;
* `mono._station` and `agc2._station` are service parameters (§3.2.8): they must not
  reach DSP_DESC, DSP_STATE, param_count or layout_fp.

`layout_fp` is NOT stored here: it is computed from the table by
`layout_fingerprint()`, using the byte stream of §3.2.6, so the demo can never
drift from its own data.
"""

from __future__ import annotations

from typing import List, Tuple

import codec

SOURCES: Tuple[str, ...] = (
    "blocks/mono/mono.cpp: kParams (type_id dfe.mono)",
    "blocks/eq/eq.cpp: kParams (type_id dfe.eq)",
    "blocks/agc2/agc2.cpp: kParams (type_id dfe.agc2)",
    "blocks/multiband/multiband.cpp: kParams (type_id dfe.multiband)",
    "blocks/limiter/limiter.cpp: kParams (type_id dfe.limiter)",
    "core/output_stage.cpp: kLoudParams (pseudo-slot out)",
)

# Device identity the fake module reports (demo values, not firmware).
DEVICE_NAME = "SB16 (demo)"
CORE_VERSION = "0.0.0"
FW_VERSION = "0.2.0"
FW_VERSION_NO_MONO = "0.1.1"

MAX_RATE_HZ = 48000
SLOT_BITS_MASK = 0x03  # bit 0 = 16 bit, bit 1 = 32 bit (§3.2.2)


def D(pid, ptype, scale, pmin, pmax, pdef, step, unit, group, advanced,
      smooth_ms, enum=()):
    """One parameter, exactly as the block table spells it."""
    return (pid, ptype, scale, pmin, pmax, pdef, step, unit, group, advanced,
            smooth_ms, enum)


# (slot name, block type_id, parameters) in chain order.
# Parameter tuple layout: (id, type, scale, min, max, def, step, unit, group,
#                        advanced, smooth_ms, enum_items)
Chain = Tuple[Tuple[str, str, Tuple[tuple, ...]], ...]

def _db(key, lo, hi, default, step=.1, advanced=True):
    return D(key, 0, 0, lo, hi, default, step, "dB", "Adaptive EQ", advanced, 50., ())


STEREO = ("stereo", "dfe.stereo", (
    D("width_pct", 0, 0, 0, 200, 100, 1, "%", "Stereo", False, 50),
    D("auto_pct", 0, 0, 0, 100, 100, 1, "%", "Stereo", False, 50),
    D("bass_mono", 2, 0, 0, 1, 0, 1, "", "Stereo", True, 0),
))
PRELIMITER = ("prelimiter", "dfe.prelimiter", (
    D("pre_gain_db", 0, 0, -6, 12, 0, .1, "dB", "Pre", False, 0),
    D("threshold_db", 0, 0, -12, 0, -1, .1, "dB", "Pre", True, 0),
    D("time_s", 0, 0, .05, 2, .4, .01, "s", "Pre", True, 0),
    D("max_reduction_db", 0, 0, 0, 12, 6, .1, "dB", "Pre", True, 0),
    D("crossover_hz", 0, 0, 80, 400, 200, 1, "Hz", "Pre", True, 0),
    D("attack_ratio", 0, 0, .01, .5, .05, .01, "", "Pre", True, 0),
    D("diff", 2, 0, 0, 1, 0, 1, "", "Pre", True, 0),
))
CLIPPER = ("clipper", "dfe.perceptual_clipper", (
    D("boost_max_db", 0, 0, -20, 20, 9, .1, "dB", "Density", False, 0),
    D("character_pct", 0, 0, 0, 5, 1, .1, "%", "Density", True, 0),
    D("ceiling_db", 0, 0, -6, 0, -1, .1, "dB", "Density", True, 0),
    D("quality", 3, 0, 0, 1, 0, 1, "", "Density", True, 0, ("Eco", "Normal")),
))

BASS_PUNCH = ("bass_punch", "dfe.bass_punch", (
    D("strength", 0, 0, 0, 100, 50, 1, "%", "Punch", False, 50),
    D("hits", 3, 0, 0, 1, 0, 1, "", "Punch", False, 0, ("Low only", "All hits")),
    D("auto", 2, 0, 0, 1, 1, 1, "", "Punch", True, 0),
    D("auto_s", 0, 0, .5, 5, 2, .1, "s", "Punch", True, 0),
))

ADAPTIVE_EQ = ("adaptive_eq", "dfe.adaptive_eq", (
    _db("color_db", -3., 3., -1.5, advanced=False),
    D("amount", 0, 0, 0., 100., 70., 1., "%", "Adaptive EQ", False, 50., ()),
    D("speed", 3, 0, 0., 1., 0., 1., "", "Adaptive EQ", True, 0., ("Calm", "Fast")),
    _db("max_boost_db", 0., 6., 3.),
    _db("max_cut_db", 0., 6., 3.),
    *(_db(f"target_{i}_db", -6., 6., 0.) for i in range(1, 6)),
    _db("protect_db", 3., 12., 6., .5),
))


MONO: Tuple[str, str, Tuple[tuple, ...]] = ("mono", "dfe.mono", (
    D("mode", 3, 0, 0.0, 3.0, 0.0, 1.0, "", "Моно", False, 20.0, ('Stereo', 'Mono', 'Mono L', 'Mono R')),
    D("polarity", 3, 0, 0.0, 2.0, 1.0, 1.0, "", "Моно", True, 20.0, ('Normal', 'Auto', 'Invert R')),
    D("_station", 1, 0, 0.0, 16777215.0, 0.0, 1.0, "", "", True, 0.0, ()),
))

# Firmware 0.1.1 and older: no Mono block. Kept for compatibility tests.
CHAIN_NO_MONO: Chain = (
    ("tone", "dfe.eq", (
    D("hpf_on", 2, 0, 0.0, 1.0, 0.0, 1.0, "", "Фильтры", False, 20.0, ()),
    D("hpf_freq", 0, 1, 10.0, 500.0, 32.0, 0.0, "Hz", "Фильтры", False, 50.0, ()),
    D("hpf_slope", 3, 0, 0.0, 1.0, 0.0, 1.0, "", "Фильтры", False, 20.0, ('12', '24')),
    D("lpf_on", 2, 0, 0.0, 1.0, 0.0, 1.0, "", "Фильтры", False, 20.0, ()),
    D("lpf_freq", 0, 1, 2000.0, 22000.0, 18400.0, 0.0, "Hz", "Фильтры", False, 50.0, ()),
    D("lpf_slope", 3, 0, 0.0, 1.0, 0.0, 1.0, "", "Фильтры", False, 20.0, ('12', '24')),
    D("ls_on", 2, 0, 0.0, 1.0, 0.0, 1.0, "", "Полки", False, 20.0, ()),
    D("ls_freq", 0, 1, 20.0, 1000.0, 100.0, 0.0, "Hz", "Полки", False, 50.0, ()),
    D("ls_gain", 0, 0, -15.0, 15.0, 0.0, 0.1, "dB", "Полки", False, 50.0, ()),
    D("ls_q", 0, 1, 0.3, 2.0, 0.707, 0.0, "", "Полки", True, 50.0, ()),
    D("hs_on", 2, 0, 0.0, 1.0, 0.0, 1.0, "", "Полки", False, 20.0, ()),
    D("hs_freq", 0, 1, 1000.0, 20000.0, 8000.0, 0.0, "Hz", "Полки", False, 50.0, ()),
    D("hs_gain", 0, 0, -15.0, 15.0, 0.0, 0.1, "dB", "Полки", False, 50.0, ()),
    D("hs_q", 0, 1, 0.3, 2.0, 0.707, 0.0, "", "Полки", True, 50.0, ()),
    D("p1_on", 2, 0, 0.0, 1.0, 0.0, 1.0, "", "Полосы", False, 20.0, ()),
    D("p1_freq", 0, 1, 20.0, 20000.0, 60.0, 0.0, "Hz", "Полосы", False, 50.0, ()),
    D("p1_gain", 0, 0, -15.0, 15.0, 0.0, 0.1, "dB", "Полосы", False, 50.0, ()),
    D("p1_q", 0, 1, 0.1, 10.0, 1.0, 0.0, "", "Полосы", True, 50.0, ()),
    D("p2_on", 2, 0, 0.0, 1.0, 0.0, 1.0, "", "Полосы", False, 20.0, ()),
    D("p2_freq", 0, 1, 20.0, 20000.0, 200.0, 0.0, "Hz", "Полосы", False, 50.0, ()),
    D("p2_gain", 0, 0, -15.0, 15.0, 0.0, 0.1, "dB", "Полосы", False, 50.0, ()),
    D("p2_q", 0, 1, 0.1, 10.0, 1.0, 0.0, "", "Полосы", True, 50.0, ()),
    D("p3_on", 2, 0, 0.0, 1.0, 0.0, 1.0, "", "Полосы", False, 20.0, ()),
    D("p3_freq", 0, 1, 20.0, 20000.0, 600.0, 0.0, "Hz", "Полосы", False, 50.0, ()),
    D("p3_gain", 0, 0, -15.0, 15.0, 0.0, 0.1, "dB", "Полосы", False, 50.0, ()),
    D("p3_q", 0, 1, 0.1, 10.0, 1.0, 0.0, "", "Полосы", True, 50.0, ()),
    D("p4_on", 2, 0, 0.0, 1.0, 0.0, 1.0, "", "Полосы", False, 20.0, ()),
    D("p4_freq", 0, 1, 20.0, 20000.0, 2000.0, 0.0, "Hz", "Полосы", False, 50.0, ()),
    D("p4_gain", 0, 0, -15.0, 15.0, 0.0, 0.1, "dB", "Полосы", False, 50.0, ()),
    D("p4_q", 0, 1, 0.1, 10.0, 1.0, 0.0, "", "Полосы", True, 50.0, ()),
    D("p5_on", 2, 0, 0.0, 1.0, 0.0, 1.0, "", "Полосы", False, 20.0, ()),
    D("p5_freq", 0, 1, 20.0, 20000.0, 6000.0, 0.0, "Hz", "Полосы", False, 50.0, ()),
    D("p5_gain", 0, 0, -15.0, 15.0, 0.0, 0.1, "dB", "Полосы", False, 50.0, ()),
    D("p5_q", 0, 1, 0.1, 10.0, 1.0, 0.0, "", "Полосы", True, 50.0, ()),
    D("p6_on", 2, 0, 0.0, 1.0, 0.0, 1.0, "", "Полосы", False, 20.0, ()),
    D("p6_freq", 0, 1, 20.0, 20000.0, 12000.0, 0.0, "Hz", "Полосы", False, 50.0, ()),
    D("p6_gain", 0, 0, -15.0, 15.0, 0.0, 0.1, "dB", "Полосы", False, 50.0, ()),
    D("p6_q", 0, 1, 0.1, 10.0, 1.0, 0.0, "", "Полосы", True, 50.0, ()),
    D("tilt_on", 2, 0, 0.0, 1.0, 0.0, 1.0, "", "Наклон (Tilt)", False, 20.0, ()),
    D("tilt_gain", 0, 0, -6.0, 6.0, 0.0, 0.1, "dB", "Наклон (Tilt)", False, 50.0, ()),
    D("tilt_freq", 0, 1, 200.0, 5000.0, 1000.0, 0.0, "Hz", "Наклон (Tilt)", True, 50.0, ()),
    )),
    ("agc2", "dfe.agc2", (
    D("crossover_hz", 0, 1, 300.0, 3000.0, 900.0, 0.0, "Hz", "AGC", True, 50.0, ()),
    D("target_db", 0, 0, -30.0, -6.0, -18.0, 0.1, "dB", "AGC", False, 0.0, ()),
    D("low_offset_db", 0, 0, -6.0, 6.0, 0.0, 0.1, "dB", "AGC", True, 0.0, ()),
    D("high_offset_db", 0, 0, -6.0, 6.0, 0.0, 0.1, "dB", "AGC", True, 0.0, ()),
    D("max_boost_db", 0, 0, 0.0, 18.0, 9.0, 0.1, "dB", "AGC", True, 0.0, ()),
    D("max_cut_db", 0, 0, 0.0, 18.0, 12.0, 0.1, "dB", "AGC", True, 0.0, ()),
    D("attack_low_s", 0, 1, 0.05, 1.0, 0.25, 0.0, "s", "AGC", True, 0.0, ()),
    D("attack_high_s", 0, 1, 0.05, 1.0, 0.25, 0.0, "s", "AGC", True, 0.0, ()),
    D("release_s", 0, 1, 0.5, 10.0, 2.0, 0.0, "s", "AGC", True, 0.0, ()),
    D("gate_db", 0, 0, -80.0, -30.0, -45.0, 0.1, "dB", "AGC", True, 0.0, ()),
    D("mode", 3, 0, 0.0, 1.0, 0.0, 1.0, "", "AGC", False, 0.0, ('linked', 'ms')),
    D("ms_width_db", 0, 0, 0.0, 6.0, 3.0, 0.1, "dB", "AGC", True, 0.0, ()),
    D("rms_ms", 0, 1, 5.0, 200.0, 50.0, 0.0, "ms", "AGC", True, 0.0, ()),
    D("_station", 1, 0, 0.0, 16777215.0, 0.0, 1.0, "", "", True, 0.0, ()),
    D("station_ramp_ms", 0, 0, 20.0, 2000.0, 50.0, 1.0, "ms", "AGC", True, 0.0, ()),
    D("capture_s", 0, 0, 0.0, 10.0, 3.0, 0.1, "s", "AGC", True, 0.0, ()),
    D("capture_speed", 0, 0, 1.0, 10.0, 4.0, 1.0, "", "AGC", True, 0.0, ()),
    D("silence_reset_s", 0, 0, 0.5, 10.0, 2.5, 0.1, "s", "AGC", True, 0.0, ()),
    D("amount", 0, 0, 0.0, 100.0, 100.0, 1.0, "%", "AGC", False, 50.0, ()),
    D("band_gate_db", 0, 0, -80.0, -30.0, -55.0, 0.1, "dB", "AGC", True, 0.0, ()),
    D("band_link_db", 0, 0, 0.0, 12.0, 4.0, 0.1, "dB", "AGC", True, 0.0, ()),
    )),
    ("multiband", "dfe.multiband", (
    D("thr_1_ofs_db", 0, 0, -12.0, 12.0, 0.0, 0.1, "dB", "Multiband", True, 0.0, ()),
    D("ratio_1", 0, 1, 1.0, 20.0, 2.5, 0.0, "", "Multiband", True, 0.0, ()),
    D("attack_1_ms", 0, 1, 0.5, 200.0, 20.0, 0.0, "ms", "Multiband", True, 0.0, ()),
    D("release_1_ms", 0, 1, 10.0, 2000.0, 200.0, 0.0, "ms", "Multiband", True, 0.0, ()),
    D("makeup_1_db", 0, 0, 0.0, 12.0, 0.0, 0.1, "dB", "Multiband", True, 0.0, ()),
    D("thr_2_ofs_db", 0, 0, -12.0, 12.0, 0.0, 0.1, "dB", "Multiband", True, 0.0, ()),
    D("ratio_2", 0, 1, 1.0, 20.0, 2.5, 0.0, "", "Multiband", True, 0.0, ()),
    D("attack_2_ms", 0, 1, 0.5, 200.0, 10.0, 0.0, "ms", "Multiband", True, 0.0, ()),
    D("release_2_ms", 0, 1, 10.0, 2000.0, 150.0, 0.0, "ms", "Multiband", True, 0.0, ()),
    D("makeup_2_db", 0, 0, 0.0, 12.0, 0.0, 0.1, "dB", "Multiband", True, 0.0, ()),
    D("thr_3_ofs_db", 0, 0, -12.0, 12.0, 0.0, 0.1, "dB", "Multiband", True, 0.0, ()),
    D("ratio_3", 0, 1, 1.0, 20.0, 2.5, 0.0, "", "Multiband", True, 0.0, ()),
    D("attack_3_ms", 0, 1, 0.5, 200.0, 5.0, 0.0, "ms", "Multiband", True, 0.0, ()),
    D("release_3_ms", 0, 1, 10.0, 2000.0, 120.0, 0.0, "ms", "Multiband", True, 0.0, ()),
    D("makeup_3_db", 0, 0, 0.0, 12.0, 0.0, 0.1, "dB", "Multiband", True, 0.0, ()),
    D("thr_4_ofs_db", 0, 0, -12.0, 12.0, 0.0, 0.1, "dB", "Multiband", True, 0.0, ()),
    D("ratio_4", 0, 1, 1.0, 20.0, 2.5, 0.0, "", "Multiband", True, 0.0, ()),
    D("attack_4_ms", 0, 1, 0.5, 200.0, 3.0, 0.0, "ms", "Multiband", True, 0.0, ()),
    D("release_4_ms", 0, 1, 10.0, 2000.0, 100.0, 0.0, "ms", "Multiband", True, 0.0, ()),
    D("makeup_4_db", 0, 0, 0.0, 12.0, 0.0, 0.1, "dB", "Multiband", True, 0.0, ()),
    D("thr_5_ofs_db", 0, 0, -12.0, 12.0, 0.0, 0.1, "dB", "Multiband", True, 0.0, ()),
    D("ratio_5", 0, 1, 1.0, 20.0, 2.5, 0.0, "", "Multiband", True, 0.0, ()),
    D("attack_5_ms", 0, 1, 0.5, 200.0, 3.0, 0.0, "ms", "Multiband", True, 0.0, ()),
    D("release_5_ms", 0, 1, 10.0, 2000.0, 100.0, 0.0, "ms", "Multiband", True, 0.0, ()),
    D("makeup_5_db", 0, 0, 0.0, 12.0, 0.0, 0.1, "dB", "Multiband", True, 0.0, ()),
    D("thr_6_ofs_db", 0, 0, -12.0, 12.0, 0.0, 0.1, "dB", "Multiband", True, 0.0, ()),
    D("ratio_6", 0, 1, 1.0, 20.0, 2.5, 0.0, "", "Multiband", True, 0.0, ()),
    D("attack_6_ms", 0, 1, 0.5, 200.0, 3.0, 0.0, "ms", "Multiband", True, 0.0, ()),
    D("release_6_ms", 0, 1, 10.0, 2000.0, 100.0, 0.0, "ms", "Multiband", True, 0.0, ()),
    D("makeup_6_db", 0, 0, 0.0, 12.0, 0.0, 0.1, "dB", "Multiband", True, 0.0, ()),
    D("xover_1_ofs_oct", 0, 0, -1.0, 1.0, 0.0, 0.01, "oct", "Multiband", True, 0.0, ()),
    D("xover_2_ofs_oct", 0, 0, -1.0, 1.0, 0.0, 0.01, "oct", "Multiband", True, 0.0, ()),
    D("xover_3_ofs_oct", 0, 0, -1.0, 1.0, 0.0, 0.01, "oct", "Multiband", True, 0.0, ()),
    D("xover_4_ofs_oct", 0, 0, -1.0, 1.0, 0.0, 0.01, "oct", "Multiband", True, 0.0, ()),
    D("xover_5_ofs_oct", 0, 0, -1.0, 1.0, 0.0, 0.01, "oct", "Multiband", True, 0.0, ()),
    D("knee_db", 0, 0, 0.0, 12.0, 6.0, 0.1, "dB", "Multiband", True, 0.0, ()),
    D("master_attack", 0, 0, 0.25, 4.0, 1.0, 0.01, "x", "Multiband", False, 0.0, ()),
    D("master_release", 0, 0, 0.25, 4.0, 1.0, 0.01, "x", "Multiband", False, 0.0, ()),
    D("quality", 3, 0, 0.0, 2.0, 1.0, 1.0, "", "Multiband", True, 0.0, ('eco', 'normal', 'hq')),
    )),
    ("limiter", "dfe.limiter", (
    D("ceiling_db", 0, 0, -6.0, 0.0, -1.0, 0.1, "dB", "Лимитер", False, 0.0, ()),
    D("lookahead_ms", 0, 0, 1.0, 5.0, 5.0, 0.1, "ms", "Лимитер", True, 0.0, ()),
    D("release_ms", 0, 1, 10.0, 1000.0, 100.0, 0.0, "ms", "Лимитер", False, 0.0, ()),
    D("hold_ms", 0, 0, 0.0, 50.0, 10.0, 0.1, "ms", "Лимитер", True, 0.0, ()),
    )),
    ("out", "out", (
    D("loud_on", 2, 0, 0.0, 1.0, 0.0, 1.0, "", "Тонкомпенсация", False, 0.0, ()),
    D("loud_bass_db", 0, 0, 0.0, 15.0, 10.0, 0.1, "dB", "Тонкомпенсация", False, 0.0, ()),
    D("loud_high_db", 0, 0, 0.0, 10.0, 6.0, 0.1, "dB", "Тонкомпенсация", False, 0.0, ()),
    D("loud_bass_hz", 0, 1, 60.0, 300.0, 200.0, 1.0, "Hz", "Тонкомпенсация", True, 0.0, ()),
    D("loud_high_hz", 0, 1, 3000.0, 12000.0, 7000.0, 10.0, "Hz", "Тонкомпенсация", True, 0.0, ()),
    D("loud_start_db", 0, 0, 0.0, 30.0, 0.0, 0.5, "dB", "Тонкомпенсация", True, 0.0, ()),
    D("loud_full_db", 0, 0, 10.0, 60.0, 40.0, 0.5, "dB", "Тонкомпенсация", True, 0.0, ()),
    D("norm_on", 2, 0, 0.0, 1.0, 0.0, 1.0, "", "Нормализация", False, 0.0, ()),
    D("norm_target_lufs", 0, 0, -23.0, -10.0, -14.0, 0.5, "LUFS", "Нормализация", False, 0.0, ()),
    D("norm_max_db", 0, 0, 0.0, 12.0, 9.0, 0.5, "dB", "Нормализация", True, 0.0, ()),
    D("norm_fast_db_s", 0, 0, 0.1, 5.0, 1.0, 0.1, "dB/s", "Нормализация", True, 0.0, ()),
    D("norm_fast_s", 0, 0, 0.0, 60.0, 20.0, 1.0, "s", "Нормализация", True, 0.0, ()),
    D("norm_slow_db_s", 0, 0, 0.01, 1.0, 0.1, 0.01, "dB/s", "Нормализация", True, 0.0, ()),
    D("norm_deadzone_db", 0, 0, 0.0, 2.0, 0.5, 0.1, "dB", "Нормализация", True, 0.0, ()),
    D("norm_capture_silence_s", 0, 0, 0.1, 2.0, 0.3, 0.05, "s", "Нормализация", True, 0.0, ()),
    D("norm_silence_reset_s", 0, 0, 0.5, 10.0, 2.5, 0.1, "s", "Нормализация", True, 0.0, ()),
    D("norm_regate_s", 0, 0, 1.0, 10.0, 3.0, 0.5, "s", "Нормализация", True, 0.0, ()),
    D("norm_jump_lu", 0, 0, 3.0, 12.0, 6.0, 0.5, "LU", "Нормализация", True, 0.0, ()),
    D("norm_jump_s", 0, 0, 0.5, 5.0, 1.5, 0.1, "s", "Нормализация", True, 0.0, ()),
    D("norm_fast_down_db_s", 0, 0, 0.5, 10.0, 3.0, 0.5, "dB/s", "Нормализация", True, 0.0, ()),
    D("norm_reset_ramp_ms", 0, 0, 20.0, 2000.0, 50.0, 10.0, "ms", "Нормализация", True, 0.0, ()),
    D("night_on", 2, 0, 0.0, 1.0, 0.0, 1.0, "", "Ночной режим", False, 0.0, ()),
    D("night_thr_db", 0, 0, -50.0, -10.0, -24.0, 0.5, "dBFS", "Ночной режим", True, 0.0, ()),
    D("night_ratio", 0, 1, 1.0, 4.0, 2.0, 0.1, "", "Ночной режим", True, 0.0, ()),
    D("night_max_db", 0, 0, 0.0, 18.0, 12.0, 0.5, "dB", "Ночной режим", True, 0.0, ()),
    D("night_attack_ms", 0, 1, 50.0, 2000.0, 420.0, 10.0, "ms", "Ночной режим", True, 0.0, ()),
    D("night_release_ms", 0, 1, 100.0, 5000.0, 1050.0, 10.0, "ms", "Ночной режим", True, 0.0, ()),
    D("night_gate_db", 0, 0, -80.0, -40.0, -60.0, 1.0, "dBFS", "Ночной режим", True, 0.0, ()),
    D("night_full_db", 0, 0, -60.0, -10.0, -30.0, 1.0, "dB", "Ночной режим", True, 0.0, ()),
    D("lufs_mode", 3, 0, 0.0, 2.0, 0.0, 1.0, "", "Нормализация", True, 0.0, ('auto', 'always', 'off')),
    )),
)

# Firmware 0.2.0: what the demo module is by default.
CHAIN: Chain = (MONO,) + CHAIN_NO_MONO


def _is_service(full_id: str) -> bool:
    """§3.2.8: the LOCAL part of "<slot>.<id>" starting with "_" is service."""
    local = full_id.split(".", 1)[1] if "." in full_id else full_id
    return local.startswith("_")


def build_params(chain: Chain = CHAIN) -> Tuple[codec.ParamDesc, ...]:
    """Expand ``chain`` into protocol records with gapless protocol indices.

    Service parameters are skipped before numbering, so `index` runs 0..N-1
    with no holes (§3.2.8). `slot` is the chain position, `out` last.
    """
    records: List[codec.ParamDesc] = []
    index = 0
    for slot_index, (slot, _type_id, params) in enumerate(chain):
        for (pid, ptype, scale, pmin, pmax, pdef, step, unit, group,
             advanced, smooth_ms, enum) in params:
            full_id = f"{slot}.{pid}"
            if _is_service(full_id):
                continue
            records.append(codec.ParamDesc(
                index=index,
                slot=slot_index,
                type=ptype,
                scale=scale,
                flags=codec.PARAM_FLAG_ADVANCED if advanced else 0,
                value_size=4,
                min=pmin,
                max=pmax,
                default=pdef,
                step=step,
                smooth_ms=smooth_ms,
                param_id=full_id,
                group=group,
                enum_items=tuple(enum),
            ))
            index += 1
    return tuple(records)


def slot_names(chain: Chain = CHAIN) -> Tuple[str, ...]:
    """Chain slot names, pseudo-slot `out` last (§3.2.6 order)."""
    return tuple(slot for slot, _type_id, _params in chain)


def fnv1a32(data: bytes) -> int:
    """FNV-1a 32 bit, as proto/dfe_proto_fp.c computes it."""
    h = 0x811C9DC5
    for byte in data:
        h = ((h ^ byte) * 0x01000193) & 0xFFFFFFFF
    return h


def layout_fingerprint(records=None, chain: Chain = CHAIN) -> int:
    """§3.2.6: slot name + 0x00, then each full id + 0x00, nothing else."""
    if records is None:
        records = build_params(chain)
    by_slot: dict = {}
    for rec in records:
        by_slot.setdefault(rec.slot, []).append(rec.param_id)
    stream = bytearray()
    for slot_index, slot in enumerate(slot_names(chain)):
        stream += slot.encode("utf-8") + b"\x00"
        for param_id in by_slot.get(slot_index, ()):
            stream += param_id.encode("utf-8") + b"\x00"
    return fnv1a32(bytes(stream))

