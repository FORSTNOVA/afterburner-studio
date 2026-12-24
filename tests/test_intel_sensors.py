import unittest
from unittest.mock import Mock, patch

from system_monitor import CpuUsage
from intel_sensors import Core, IntelSensors, core_usage, on_core


class IntelTelemetryTests(unittest.TestCase):
    def test_physical_core_combines_sibling_times_and_retains_first_cpu_id(self):
        reader = CpuUsage()
        with patch("system_monitor.idle_snapshot",side_effect=[(0,(0,0,0)), (1000000000,(7500000,2500000,0))]):
            self.assertIsNone(reader.read(0))
            logical = reader.read(1)
        self.assertEqual(logical, [25,75,100])
        self.assertEqual(core_usage(0b011,logical),50)
        self.assertEqual(core_usage(0b100,logical),100)
        self.assertEqual(Core(0b1100,"P 核 2").key,"core.2")

    def test_temperature_uses_dts_distance_and_selected_register(self):
        sensor = IntelSensors.__new__(IntelSensors)
        for package, register in ((False, 0x19C), (True, 0x1B1)):
            sensor._read = Mock(side_effect=[100 << 16, (1 << 31) | (58 << 16)])
            self.assertEqual(sensor.temperature(package), "42 °C")
            self.assertEqual([c.args[0] for c in sensor._read.call_args_list], [0x1A2, register])
        sensor._read = Mock(side_effect=[100 << 16, 0])
        with self.assertRaisesRegex(ValueError, "有效的温度"):
            sensor.temperature(False)

    def test_rapl_energy_rollover_and_resume(self):
        sensor = IntelSensors.__new__(IntelSensors)
        sensor.energy_unit = 0.5
        sensor.previous_energy = None
        sensor._read = Mock(side_effect=[0xfffffff0, 0x10, 0x30, 0x50])
        with patch("intel_sensors.time.monotonic", side_effect=[1., 2., 100., 102.]):
            self.assertEqual([sensor.power() for _ in range(4)], ["采样中", "16.0 W", "采样中", "8.0 W"])

    def test_thread_mask_restored_after_failed_sample(self):
        with patch("intel_sensors.KERNEL") as kernel:
            kernel.GetCurrentThread.return_value = 12
            kernel.SetThreadAffinityMask.side_effect = [0xff, 4]
            with self.assertRaisesRegex(OSError, "failed sample"):
                with on_core(4):
                    raise OSError("failed sample")
            self.assertEqual([c.args for c in kernel.SetThreadAffinityMask.call_args_list], [(12,4), (12,0xff)])
