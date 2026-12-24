import unittest
from unittest.mock import Mock, patch
import winreg

from gpu_monitor import Graphics
from nvidia_driver import ClockOffset, Pci
from monitor_options import load_power_mode
from nvml_tuning import transaction
from standalone import OverlayMetrics, Studio, OSD_READING


class PowerTests(unittest.TestCase):
    def test_mode_switch_shares_sample_with_log_and_editor(self):
        gpu = Mock()
        gpu.estimate_watts.return_value = 89.9
        gpu.precise.watts.return_value = 92.4
        gpu.clocks.return_value = [0,0,1,2902000]+[0]*6+[1,15001000]
        m = OverlayMetrics(Mock(), "low")
        enabled = {"clock", "memclock", "power"}
        v = m.read(10, None, gpu, enabled)
        self.assertEqual(v, {"clock":"2902 MHz", "memclock":"15001 MHz", "power":"~90 W"})
        self.assertEqual(OSD_READING.fullmatch(v["power"]).groups(), ("~90","W"))
        gpu.precise.watts.assert_not_called()
        m.mode = "exact"
        for t in (10,10.2,10.4,10.6,10.8):
            self.assertEqual(m.read(t,None,gpu,enabled)["power"], "~90 W")
        gpu.clocks.assert_called_once()
        self.assertEqual(m.read(11,None,gpu,enabled)["power"], "92 W")
        gpu.estimate_watts.assert_called_once()
        gpu.precise.watts.assert_called_once()
        self.assertEqual(gpu.clocks.call_count,2)

    def test_missing_power_is_a_visible_failure(self):
        gpu = Mock()
        gpu.estimate_watts.side_effect = RuntimeError("topology")
        gpu.precise.watts.side_effect = OSError("worker")
        for mode, detail in (("low","topology"), ("exact","worker")):
            v = OverlayMetrics(Mock(),mode).read(10,None,gpu,{"power"})
            self.assertIn(detail,v["power"])
        gpu.estimate_watts.assert_called_once()
        gpu.precise.watts.assert_called_once()

    def test_return_to_low_releases_precise_worker(self):
        app = Mock(power_mode="exact")
        app.mode_buttons = {"low": Mock(), "exact": Mock()}
        with patch("standalone.save_power_mode") as save:
            Studio.change_power_mode(app,"low")
        save.assert_called_once_with("low")
        app.mode_buttons["low"].configure.assert_called_once_with(style="Accent.TButton")
        app.gpu.precise.close.assert_called_once()
        self.assertEqual(app.overlay_metrics.mode,"low")

    def test_bad_registry_mode_rejected(self):
        with patch("winreg.OpenKey"), patch("winreg.QueryValueEx",return_value=("other",winreg.REG_SZ)):
            with self.assertRaises(ValueError):
                load_power_mode()

    def test_estimated_power_uses_default_not_limit(self):
        gpu = Mock()
        gpu.initial.default_mw = 300000
        def topology(key, name, data):
            self.assertEqual(key,0xedcf624e)
            data[1], data[4] = 2, 50000
        gpu.device.call.side_effect = topology
        self.assertEqual(Graphics.estimate_watts(gpu),150)
        gpu.initial.default_mw = 0
        with self.assertRaises(RuntimeError):
            Graphics.estimate_watts(gpu)

    def test_driver_switch_rejected_before_writing(self):
        with patch("nvml_tuning.GPU") as driver:
            gpu = driver.return_value
            gpu.pci_info.return_value.bus_id = b"00000000:03:00.0"
            with self.assertRaisesRegex(RuntimeError, "PCI"):
                transaction("core","00000000:01:00.0","15",None)
            gpu.set_value.assert_not_called()
            gpu.call.assert_called_once_with("nvmlShutdown")

    def test_tuning_dispatch_and_readback_without_hardware_writes(self):
        board = "00000000:01:00.0"
        for kind,value,index in (("core","300",None),("memory","+2000",None),
                                 ("power","300",None),("fan",42,1),("fan",None,1)):
            with self.subTest(kind=kind,value=value), patch("nvml_tuning.GPU") as driver:
                gpu = driver.return_value
                gpu.pci_info.return_value = Pci(bus_id=board.encode())
                gpu.clock.side_effect = (ClockOffset(offset=300),ClockOffset(offset=4000))
                gpu.scalar.side_effect = (300000,300000,2,31,32)
                snapshot = transaction(kind,board,value,index)
                if kind == "fan":
                    gpu.fan.assert_called_once_with(1,value)
                elif kind == "memory":
                    gpu.set_memory_offset.assert_called_once_with("+2000")
                else:
                    gpu.set_value.assert_called_once_with(kind,300)
                self.assertEqual(snapshot["fans"],[31,32])
                self.assertEqual(snapshot["watts"],300)
                gpu.call.assert_called_once_with("nvmlShutdown")

    def test_readback_failure_is_not_reported_as_success(self):
        with patch("nvml_tuning.GPU") as driver:
            gpu = driver.return_value
            gpu.pci_info.return_value.bus_id = b"00000000:01:00.0"
            gpu.set_value.side_effect = RuntimeError("readback mismatch")
            with self.assertRaisesRegex(RuntimeError,"readback mismatch"):
                transaction("core","00000000:01:00.0","300",None)
            gpu.call.assert_called_once_with("nvmlShutdown")
