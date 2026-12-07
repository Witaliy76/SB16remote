"""Pure volume_ui helper tests."""

from __future__ import annotations

import pathlib
import sys
import unittest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
from volume_ui import (  # noqa: E402
    balance_thumb,
    clamp_balance_core,
    clamp_volume_cdb_core,
    fader_thumb_cdb,
    format_volume_readout,
    merge_volume_fields,
    snap_fader_cdb,
    volume_dict,
)


class TestVolumeUi(unittest.TestCase):
    def test_fader_thumb_end_stops(self):
        self.assertEqual(fader_thumb_cdb(-8000), -6000)
        self.assertEqual(fader_thumb_cdb(50), 0)
        self.assertEqual(fader_thumb_cdb(-2500), -2500)

    def test_snap_half_db(self):
        self.assertEqual(snap_fader_cdb(-123), -100)
        self.assertEqual(snap_fader_cdb(-160), -150)

    def test_merge_preserves_out_of_range(self):
        base = volume_dict(-8000, 0, 30)
        v, m, b = merge_volume_fields(base, mute=1)
        self.assertEqual((v, m, b), (-8000, 1, 30))

    def test_core_clamps(self):
        self.assertEqual(clamp_volume_cdb_core(-20000), -12000)
        self.assertEqual(clamp_volume_cdb_core(100), 0)
        self.assertEqual(clamp_balance_core(90), 60)
        self.assertEqual(clamp_balance_core(-90), -60)

    def test_balance_thumb(self):
        self.assertEqual(balance_thumb(30), 12)
        self.assertEqual(balance_thumb(-30), -12)

    def test_locked_readout(self):
        self.assertEqual(format_volume_readout(-1400, locked=True), "—")
        self.assertEqual(format_volume_readout(-1400, locked=False), "-14.0 dB")


if __name__ == "__main__":
    unittest.main()
