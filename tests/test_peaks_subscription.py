"""Exercise the actual v1 SUBSCRIBE builder without opening a port."""
from types import SimpleNamespace
import unittest

import demo_module
import meters
import proto_v1
import transport


class PeaksSubscription(unittest.TestCase):
    def test_mask_tracks_published_ids(self):
        for slots in [(), ("prelimiter",), ("clipper",), ("prelimiter", "clipper")]:
            with self.subTest(slots=slots):
                book = meters.MeterBook()
                records = demo_module._build_meter_records(("stereo",) + slots)
                book.load(records, 123)
                payload = transport.PultTransport._subscribe_payload(
                    SimpleNamespace(_meter_book=book), proto_v1.STREAM_BLOCK_METERS, 15
                )
                mask = payload[8:]
                self.assertEqual(len(mask), payload[7])
                selected = {r.meter_id for r in records
                            if r.index // 8 < len(mask) and mask[r.index // 8] & (1 << (r.index % 8))}
                for m in meters.PEAK_METERS:
                    self.assertEqual(m.meter_id in selected, m.meter_id.split(".")[0] in slots)
