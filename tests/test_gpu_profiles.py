import json
import unittest
from dataclasses import asdict, replace
from types import SimpleNamespace
from unittest.mock import Mock, patch

import gpu_profiles as gp
from nvml_tuning import transaction
from nvidia_driver import GPU
from vf_driver import Point


BOARD = "GPU-12345678-1234-5678-9012-0123456789ab"


def settings():
    return gp.Settings(BOARD, 0, 2001, 285500, (None, 55),
                       tuple((i, 450000 + 6250*i, 15000*i % 260000) for i in range(127)))


class SlotTests(unittest.TestCase):
    def test_round_trip_127_points_half_mhz_mixed_fans(self):
        entry = gp.Slot("游戏档", settings())
        result = gp.Slot.decode(json.dumps(asdict(entry)))
        self.assertEqual(result, entry)
        name, clocks, extra = result.preview()
        self.assertEqual(name, "游戏档")
        self.assertIn("1000.5 MHz", clocks)
        self.assertIn("285.5 W", clocks)
        self.assertIn("127 点", extra)
        self.assertIn("自动 / 55%", extra)

    def test_profile_name(self):
        self.assertEqual(gp.profile_name("  日常  "), "日常")
        for bad in ("", "   ", "a"*25, "a\0b", 1):
            with self.assertRaises(ValueError):
                gp.profile_name(bad)

    def test_invalid_or_partial_data_fails(self):
        row = json.loads(json.dumps(asdict(settings())))
        for key, invalid in (
            ("uuid", ""), ("power_mw", 4.5), ("memory_raw", True), ("core_mhz", "15"),
            ("fans", [False]), ("fans", [120]), ("curve", [[0, 1, 0]]),
            ("curve", [[0, 1, 0], [1, 1, 0]]), ("curve", [[0, 1, 0], [0, 2, 0]]),
            ("curve", [[0, 1, 0], [1, 2, True]]),
        ):
            with self.subTest(key=key), self.assertRaises(ValueError):
                gp.Settings.parse({**row, key: invalid})
        with self.assertRaises(ValueError):
            gp.Settings.parse({"uuid": BOARD})

    def test_registry_type_and_corruption_surface_slot_number(self):
        with patch("winreg.OpenKey"), patch("winreg.QueryInfoKey", return_value=(0, 1, 0)), \
                patch("winreg.EnumValue", return_value=("3", "{", 1)):
            with self.assertRaisesRegex(ValueError, "3 号档"):
                gp.load_slots()

    def test_registry_store_and_remove_do_not_touch_monitor_settings(self):
        with patch("winreg.CreateKeyEx") as create, patch("winreg.SetValueEx") as write, \
                patch("winreg.DeleteValue") as delete, patch("gpu_profiles.load_slots") as load:
            slot = gp.Slot("游戏", settings())
            load.side_effect = [{2: slot}, {}]
            self.assertEqual(gp.write_slot(2, slot), {2: slot})
            self.assertEqual(create.call_args.args[1], gp.PROFILE_KEY)
            self.assertEqual(write.call_args.args[1], "2")
            self.assertEqual(gp.Slot.decode(write.call_args.args[-1]), slot)
            self.assertEqual(gp.write_slot(2, None), {})
            self.assertEqual(delete.call_args.args[1], "2")
            with self.assertRaises(ValueError):
                gp.write_slot(6, slot)

    def test_fan_policy_distinct_from_live_speed(self):
        gpu = Mock()
        gpu.scalar.side_effect = [0, 1, 48, 3]
        self.assertIsNone(GPU.fan_setting(gpu, 0))
        self.assertEqual(GPU.fan_setting(gpu, 1), 48)
        self.assertEqual(gpu.scalar.call_args.args, ("nvmlDeviceGetTargetFanSpeed", 1))
        with self.assertRaisesRegex(RuntimeError, "策略"):
            GPU.fan_setting(gpu, 2)


class Device:
    def __init__(self):
        self.state = settings()
        self.writes = []

    def uuid(self):
        return self.state.uuid

    def clock(self, domain):
        value = self.state.core_mhz if domain == 0 else self.state.memory_raw
        return SimpleNamespace(minimum=-1000, maximum=1000, offset=value)

    def scalar(self, key):
        return {"nvmlDeviceGetPowerManagementLimit": self.state.power_mw,
                "nvmlDeviceGetNumFans": len(self.state.fans)}[key]

    def memory_offset(self):
        return SimpleNamespace(minimum=-502, maximum=3000, limits="-502 to 3000 MHz")

    def fan_setting(self, index):
        return self.state.fans[index]

    def fan_limits(self):
        return 30, 100

    def power_range(self):
        return 250, 300

    def set_value(self, kind, value):
        self.writes.append((kind, value))
        if kind == "core":
            # Simulate a P0 write resetting per-point offsets.
            zero = tuple((slot, uv, 0) for slot, uv, _ in self.state.curve)
            self.state = replace(self.state, core_mhz=value, curve=zero)
        elif kind == "memory":
            self.state = replace(self.state, memory_raw=value)
        elif kind == "power":
            self.state = replace(self.state, power_mw=round(value*1000))

    def fan(self, index, speed):
        self.writes.append((index, speed))
        modes = list(self.state.fans)
        modes[index] = speed
        self.state = replace(self.state, fans=tuple(modes))

    def tables(self, device):
        return tuple(Point(i, uv, 2500000+d, d) for i, uv, d in self.state.curve), None

    def curve(self, device, points, deltas):
        self.writes.append(("curve", len(deltas)))
        self.state = replace(self.state, curve=tuple((p.slot, p.uv, d) for p, d in zip(points, deltas, strict=True)))


class ApplyTests(unittest.TestCase):
    def setUp(self):
        self.gpu = Device()
        self.old = self.gpu.state
        self.enterContext(patch("gpu_profiles.curve_tables", self.gpu.tables))
        self.enterContext(patch("gpu_profiles.apply_curve", self.gpu.curve))

    def apply(self, target):
        return gp.apply_settings(self.gpu, None, target)

    def test_same_state_has_zero_writes(self):
        self.assertEqual(self.apply(self.old), self.old)
        self.assertFalse(self.gpu.writes)

    def test_login_preflight_different_valid_profile_is_read_only(self):
        target = replace(self.old, core_mhz=100, memory_raw=2800, power_mw=270000, fans=(45, 56))
        self.gpu.pci_info = Mock(return_value=SimpleNamespace(bus_id=b"test"))
        self.gpu.call = Mock()
        with patch("nvml_tuning.GPU", return_value=self.gpu), patch("nvidia_driver.DriverProfiles"), \
                patch("vf_driver.VfDevice"):
            result = transaction("profile-check", "test", json.loads(json.dumps(asdict(target))), None)
        self.assertEqual(result, asdict(self.old))
        self.assertFalse(self.gpu.writes)
        self.gpu.call.assert_called_once_with("nvmlShutdown")

    def test_preflight_before_any_mutation(self):
        for bad in (dict(uuid=BOARD.upper()), dict(core_mhz=1001), dict(memory_raw=6001),
                    dict(power_mw=301000), dict(fans=(None,)), dict(fans=(29, 50)),
                    dict(curve=self.old.curve[:-1]), dict(curve=((0, 490000, 0), *self.old.curve[1:])),
                    dict(curve=((0, 450000, 500001), *self.old.curve[1:]))):
            with self.subTest(field=list(bad)), self.assertRaises(ValueError):
                self.apply(replace(self.old, **bad))
            self.assertFalse(self.gpu.writes)

    def test_p0_rechecks_vf_and_preserves_raw_memory_and_fan_mode(self):
        target = replace(self.old, core_mhz=150, memory_raw=3001, fans=(45, None), power_mw=271500)
        self.assertEqual(self.apply(target), target)
        self.assertEqual(self.gpu.writes, [("power", 271.5), ("core", 150), ("memory", 3001),
                                          ("curve", 127), (0, 45), (1, None)])

    def test_nonuniform_curve_only(self):
        target = replace(self.old, curve=(*self.old.curve[:-1], (126, 1237500, -15000)))
        self.assertEqual(self.apply(target), target)
        self.assertEqual(self.gpu.writes, [("curve", 127)])

    def test_failure_midway_restores_every_other_field(self):
        self.gpu.fan = Mock(side_effect=RuntimeError("fan rejected"))
        with self.assertRaisesRegex(RuntimeError, "fan rejected.*已恢复"):
            self.apply(replace(self.old, power_mw=256500, core_mhz=115, memory_raw=711, fans=(40, 55)))
        self.assertEqual(self.gpu.state, self.old)

    def test_rollback_failure_is_reported_with_both_errors(self):
        self.gpu.fan = Mock(side_effect=RuntimeError("fan rejected"))
        update = self.gpu.set_value
        def write(key, value):
            if value == self.old.memory_raw:
                raise RuntimeError("restore rejected")
            update(key, value)
        self.gpu.set_value = write
        with self.assertRaisesRegex(RuntimeError, "fan rejected.*restore rejected"):
            self.apply(replace(self.old, memory_raw=40, fans=(50, 55)))

    def test_no_success_on_ignored_write(self):
        self.gpu.fan = Mock()
        with self.assertRaisesRegex(RuntimeError, "读回.*已恢复"):
            self.apply(replace(self.old, fans=(None, 80)))
        self.assertEqual(self.gpu.state, self.old)
