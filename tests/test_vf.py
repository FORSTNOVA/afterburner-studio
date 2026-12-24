import ctypes as c
import unittest
from unittest.mock import Mock, patch
from queue import SimpleQueue

from vf_driver import Control, Info, OcConfig, Point, ScanEvent, ScanRequest, Scanner, Status, Subscription, apply_curve
from vf_editor import CurveEditor, scan_result_text
from vf_driver import restore_scan_curve, restore_zero_curve


class CurveTests(unittest.TestCase):
    def setUp(self):
        self.original = (Point(5, 700000, 1500000, 250000), Point(38, 900000, 2700000, -50000))

    def test_windows_packet_layout(self):
        self.assertEqual([c.sizeof(t) for t in (Info, Status, Control, ScanRequest, OcConfig, Subscription)],
                         [6188, 7208, 9248, 68, 10340, 152])
        self.assertEqual(ScanEvent.data.offset, 80)

    def test_changed_slot_only_and_readback(self):
        table = Control()
        table.mask[:] = [0xffffffff]*8
        table.points[5].delta = 250000
        result = (self.original[0], Point(38,900000,2715000,-35000))
        with patch("vf_driver.curve_tables", side_effect=[(self.original,table),(result,Control())]):
            device = Mock()
            self.assertEqual(apply_curve(device,self.original,[250000,-35000]), result)
            device.call.assert_called_once_with(0x0733E009,"应用 VF 逐点偏移",table)
        self.assertEqual(list(table.mask),[0,64,0,0,0,0,0,0])
        self.assertEqual(table.points[5].delta,250000)
        self.assertEqual(table.points[38].delta,-35000)

    def test_conflicting_edits_prevent_writes(self):
        device = Mock()
        changed = (Point(5,700000,1500000,0), self.original[1])
        with patch("vf_driver.curve_tables",return_value=(changed,Control())):
            with self.assertRaisesRegex(RuntimeError,"其他程序"):
                apply_curve(device,self.original,[0,0])
        device.call.assert_not_called()

    def test_out_of_range_edit_prevents_write(self):
        device = Mock()
        with patch("vf_driver.curve_tables",return_value=(self.original,Control())):
            with self.assertRaisesRegex(ValueError,"范围"):
                apply_curve(device,self.original,[250000,501000])
        device.call.assert_not_called()

    def test_driver_result_flags(self):
        self.assertIn("GPU 忙",scan_result_text(0x98,0,0,False))
        self.assertIn("暂无",scan_result_text(0x22,0,0,False))
        self.assertIn("+120 MHz",scan_result_text(0x06,120,200,True))

    def test_restore_writes_only_changed_core_slot_and_verifies_all(self):
        restored = (self.original[0], Point(38,900000,2750000,0))
        with patch("vf_driver.curve_tables",side_effect=[
            (self.original,Control()), (self.original,Control()), (restored,Control())
        ]):
            device = Mock()
            self.assertEqual(restore_scan_curve(device,[(38,0),(130,200000),(5,250000)]),restored)
            self.assertEqual(list(device.call.call_args.args[2].mask),[0,64,0,0,0,0,0,0])

    def test_restore_incomplete_or_already_matching(self):
        device = Mock()
        with patch("vf_driver.curve_tables",return_value=(self.original,Control())):
            with self.assertRaisesRegex(RuntimeError,"缺少 1 个"):
                restore_scan_curve(device,[(5,250000),(130,0)])
            self.assertEqual(restore_scan_curve(device,[(5,250000),(38,-50000)]),self.original)
        device.call.assert_not_called()

    def test_restore_keeps_dirty_draft_on_cancel(self):
        editor = Mock(saved_scan=((5,250000),),phase="idle")
        editor.dirty.return_value = True
        with patch("vf_editor.messagebox.askyesno",return_value=False), patch("vf_editor.restore_scan_curve") as restore:
            CurveEditor.restore_scan(editor)
        restore.assert_not_called()
        editor.load_points.assert_not_called()

    def test_zero_restore_writes_only_nonzero_core_slots(self):
        from dataclasses import replace
        original = (*self.original, Point(40,950000,2800000,0))
        zero = tuple(replace(p,delta=0,khz=p.base) for p in original)
        table = Control()
        table.mask[:] = [0xffffffff] * 8
        table.points[130].delta = 200000
        device = Mock()
        with patch("vf_driver.curve_tables",side_effect=[
            (original,Control()), (original,table), (zero,Control())
        ]):
            self.assertEqual(restore_zero_curve(device),zero)
        device.call.assert_called_once_with(0x0733E009,"应用 VF 逐点偏移",table)
        self.assertEqual(list(table.mask),[32,64,0,0,0,0,0,0])
        self.assertEqual(table.points[130].delta,200000)
        device.reset_mock()
        with patch("vf_driver.curve_tables",return_value=(zero,Control())):
            self.assertEqual(restore_zero_curve(device),zero)
        device.call.assert_not_called()

    def test_zero_restore_rejects_incomplete_readback(self):
        with patch("vf_driver.curve_tables",return_value=(self.original,Control())):
            with self.assertRaisesRegex(RuntimeError,"读回与请求不同"):
                restore_zero_curve(Mock())

    def test_zero_restore_preserves_scan_and_cancelled_draft(self):
        saved = ((5,250000),(38,-50000))
        editor = Mock(saved_scan=saved,phase="idle")
        editor.dirty.return_value = True
        with patch("vf_editor.messagebox.askyesno",side_effect=[False,True]), patch("vf_editor.restore_zero_curve") as reset:
            CurveEditor.restore_zero(editor)
            reset.assert_not_called()
            editor.load_points.assert_not_called()
            CurveEditor.restore_zero(editor)
            reset.assert_called_once_with(editor.device)
            editor.load_points.assert_called_once_with(reset.return_value)
            self.assertEqual(editor.saved_scan,saved)

    def test_callback_copies_only_reported_programmable_offsets(self):
        scanner = Scanner.__new__(Scanner)
        scanner.events = SimpleQueue()
        event = ScanEvent()
        event.kind = 1
        result = event.data.completion.result
        result.status, result.stable = 6, 1
        result.offsets.mask[0] = 6
        result.offsets.points[1].delta = -15000
        result.offsets.points[2].kind = 1
        scanner._receive(None,c.pointer(event))
        result.offsets.points[1].delta = 0
        self.assertEqual(scanner.events.get_nowait(),("result",6,0,0,True,((1,-15000),)))
