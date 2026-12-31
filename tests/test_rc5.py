import json
import unittest
from pathlib import Path
import codec
import preset_rc5 as rc


class PresetVectors(unittest.TestCase):
    def test_vectors(self):
        src = Path(__file__).with_name("presets_rc5.json")
        for v in json.loads(src.read_text(encoding="utf8"))["vectors"]:
            with self.subTest(case=v["name"]):
                data = bytes.fromhex(v["payload"])
                self.assertEqual(codec.encode_frame(v["type"], data, v["flags"], v["seq"]).hex(), v["frame"])
                try:
                    fields = v["fields"]
                    if v["type"] == 211:
                        decoded = rc.metadata(data)
                        self.assertEqual(fields, {k: decoded[k] for k in fields})
                    elif v["type"] == 137:
                        self.assertEqual(rc.event(data), fields)
                    elif v["message"] == "EXTENSION":
                        rc.require(len(data) >= 2)
                    else:
                        op = "save" if v["type"]==94 else "rename" if data[1:2]==bytes([1]) else "delete"
                        rc.validate(op,data)
                        if v["valid"] and "expected_revision" not in fields:
                            bits = rc.STORAGE|rc.CAPTURE|rc.MANAGE
                            if "save_mode" in fields:
                                bits |= rc.NOW
                            self.assertEqual(rc.command(bits,op,bytes.fromhex(fields["preset_id"]),
                                bytes.fromhex(fields["request_id"]),fields.get("name",""),
                                fields.get("save_mode",0)), (v["type"], data))
                except ValueError:
                    self.assertFalse(v["valid"])
                else:
                    self.assertTrue(v["valid"])

    def test_capabilities(self):
        bits = rc.STORAGE|rc.CAPTURE
        args = (b'a'*16,b'b'*16,'name')
        self.assertEqual(rc.command(bits,'delete',*args,False),(0x57,args[0]))
        for caps,op,now in [(bits,'rename',False),(bits,'save',True),(rc.STORAGE,'save',False)]:
            with self.assertRaises(ValueError):
                rc.command(caps,op,*args,now)

    def test_write_lifecycle(self):
        from types import SimpleNamespace
        from unittest.mock import Mock
        import dataclasses
        import demo_module as dm
        from test_device_presets_ui import bench_v1_demo
        t = bench_v1_demo(dm.FakeModule(model_version=1, v1_handshake=True)).t
        t._link = SimpleNamespace(implicit_session=True)
        t._can_write = True
        t._granted_role = 0
        t._preset_storage_advertised = t._preset_op_ready = lambda: True
        events = []
        t._cb = dataclasses.replace(t._cb, on_device_presets=events.append)
        t._send_frame = Mock(side_effect=range(1,20))
        t._dsp_caps = SimpleNamespace(feature_bits=rc.STORAGE|rc.CAPTURE|rc.MANAGE|rc.NOW)
        args = ('save',b'a'*16,b'b'*16,'Мой звук',True)
        self.assertTrue(t.request_preset_store(*args))
        t._tick_preset_ops(1)
        self.assertEqual(t._send_frame.call_args.args[0],0x5e)
        t._handle_ack(SimpleNamespace(payload=bytes([1,0])))
        self.assertEqual([e['kind'] for e in events],['store_ack'])
        self.assertTrue(t.request_preset_store(*args))
        t._tick_preset_ops(2)
        t._handle_ack(SimpleNamespace(payload=bytes([2,2])))
        t._tick_preset_ops(20)
        self.assertEqual(t._send_frame.call_count,2)
        self.assertEqual(events[-1]['result'],2)
        t._dsp_caps.feature_bits=rc.STORAGE|rc.CAPTURE
        self.assertTrue(t.request_preset_store('delete',args[1],args[2],'',False))
        t._clock=lambda:30
        for seq in range(3,9):
            t._tick_preset_ops(32)
            self.assertEqual(t._send_frame.call_args.args[0],0x57)
            t._handle_ack(SimpleNamespace(payload=bytes([seq,2])))
            t._tick_preset_ops(30.5)
            self.assertEqual(t._send_frame.call_count,seq)
        self.assertIsNone(t._preset_job)
        self.assertTrue(events[-1]['legacy'])

    def test_commit_busy_only_retries_commit(self):
        from test_presets import Harness, content, transfer_reply, ack_frame, PRESET_ID
        import proto_v1
        h=Harness()
        h.transfer.start(h.now,PRESET_ID,"Test",content())
        h.tick()
        h.feed(transfer_reply())
        h.tick()
        h.feed(ack_frame(h.last_seq(),codec.ACK_OK))
        h.tick()
        h.advance(4.99)
        h.tick()
        self.assertEqual(len(h.sent),3)
        for _ in range(5):
            seq=h.last_seq()
            h.feed(ack_frame(seq,codec.ACK_BUSY))
            h.advance(.99)
            h.tick()
            self.assertEqual(h.last_seq(),seq)
            h.advance(.02)
            h.tick()
            self.assertNotEqual(seq,h.last_seq())
        h.feed(ack_frame(h.last_seq(),codec.ACK_BUSY))
        self.assertFalse(h.transfer.active)
        self.assertEqual(h.sent_types()[2:],[proto_v1.MSG_PRESET_COMMIT]*6)

    def test_bridge_permissions_and_correlation(self):
        from bridge import PultBridge
        from unittest.mock import Mock
        b=PultBridge(demo=True,v1_handshake=True)
        b._transport=Mock()
        pid,token="aa"*16,"bb"*16
        b._state.update(port_open=True,last_frame_at=b._clock(),
                        link=dict(implicit_session=False,can_write=True,role=2),
                        model=dict(feature_bits=rc.STORAGE|rc.CAPTURE,epoch=1))
        b._on_device_presets(dict(kind="list",items=[],meta=dict(slots=[dict(id=pid,populated=False)])))
        self.assertFalse(b.store_preset("save",pid,token,"Test",False)["ok"])
        b._state["link"]["implicit_session"]=True
        self.assertFalse(b.store_preset("save","cc"*16,token,"Test",False)["ok"])
        self.assertTrue(b.store_preset("save",pid,token,"Test",False)["ok"])
        b._on_device_presets(dict(kind="store_ack",result=0,request_id=token))
        b._on_device_presets(dict(kind="storage",operation=1,request_id="dd"*16,preset_id=pid,phase=3))
        self.assertIsNone(b.get_device_presets()["storage"])
        b._on_device_presets(dict(kind="storage",operation=1,request_id=token,preset_id=pid,phase=3))
        self.assertEqual(b.get_device_presets()["storage"]["phase"],3)

    def test_preset_write_preference_survives_restart(self):
        import tempfile
        import ui_settings
        with tempfile.TemporaryDirectory() as d:
            path=Path(d)/"settings.json"
            self.assertEqual(ui_settings.load_settings(path)["preset_write_mode"],"now")
            ui_settings.save_settings({"preset_write_mode":"pause"},path)
            ui_settings.save_settings({"language":"en"},path)
            self.assertEqual(ui_settings.load_settings(path)["preset_write_mode"],"pause")

    def test_wire_status_event_and_selection(self):
        import demo_module as dm
        from test_device_presets_ui import bench_v1_demo
        from unittest.mock import Mock
        t=bench_v1_demo(dm.FakeModule(model_version=1,v1_handshake=True)).t
        t._conn=t._model=None
        t._safe_cb=Mock()
        vectors=json.loads(Path(__file__).with_name("presets_rc5.json").read_text())["vectors"]
        for v in vectors:
            if v["type"]!=137:
                continue
            t._safe_cb.reset_mock()
            t._handle_frame(codec.Frame(type=137,flags=0,seq=61,payload=bytes.fromhex(v["payload"])))
            if v["valid"] and v["fields"]["operation"]!=2:
                t._safe_cb.assert_called_once_with("on_device_presets",dict(kind="storage",**v["fields"]))
            else:
                t._safe_cb.assert_not_called()
