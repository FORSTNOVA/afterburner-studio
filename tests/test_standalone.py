import ctypes as c
from pathlib import Path
import subprocess
import sys
import unittest
from unittest.mock import Mock, patch

from frame_monitor import FrameStats, GameWindow
from nvidia_driver import Application, ClockOffset, GPU, MemoryOffset, Profile, Setting
from standalone import Overlay, OverlayMetrics, Studio
from overlay_layout import Placement
from monitor_targets import unique_names
from vf_driver import Point
from vf_editor import CurveEditor


class StandaloneTests(unittest.TestCase):
    def test_optional_modules_do_not_load_on_import(self):
        # The test runner already imported the editor, so inspect a clean interpreter.
        subprocess.run([sys.executable, "-c", """
import sys
import standalone
optional = {"vf_editor", "performance_view", "xml.etree.ElementTree", "monitor_page", "metric_catalog",
            "selection_controls", "metric_table", "tkinter.colorchooser", "windows_startup",
            "gpu_profiles", "profile_page", "profile_manager"}
assert not optional.intersection(sys.modules), optional.intersection(sys.modules)
"""], cwd=Path(__file__).resolve().parents[1], check=True)

    def test_log_viewer_opens_only_after_selection(self):
        ui = Mock()
        with patch("standalone.filedialog.askopenfilename", side_effect=["", "capture.csv"]), \
             patch("performance_view.show_recording") as show:
            Studio.open_recording(ui)
            show.assert_not_called()
            Studio.open_recording(ui)
            show.assert_called_once_with(ui.root, Path("capture.csv"))

    def test_open_curve_reuses_editor(self):
        ui = Mock(curve_editor=None)
        with patch("vf_editor.CurveEditor") as editor:
            Studio.open_curve(ui)
            Studio.open_curve(ui)
            editor.assert_called_once()
            self.assertIs(ui.curve_editor, editor.return_value)
            ui.curve_editor.show.assert_called_once()

    def test_overlay_table_aligns_builtin_and_external_readings(self):
        root = Mock()
        root.winfo_fpixels.return_value = 96
        root.winfo_screenwidth.return_value = 1920
        root.winfo_screenheight.return_value = 1080
        overlay = Overlay(root)
        placement = Placement(size=14, overrides={"fps":{"size":20}})
        labels = {"HWiNFO/power":"CPU power","fps":"Framerate","ram":"RAM","low":"1% Low"}
        values = {"HWiNFO/power":"7 W","fps":"9.8","ram":"5.2 / 31.7 GiB","low":"采样中"}
        face = Mock()
        face.measure.side_effect = lambda text: 8*len(text)
        face.metrics.return_value = 18
        with patch("standalone.font.Font",return_value=face), patch("standalone.GameSurface"):
            overlay.layout(set(),labels,placement)
            game = GameWindow(1,200,300,1000,700,2)
            overlay.show(game,values,placement)
            first = [(run.x,run.y) for run in overlay.runs]
            self.assertEqual(list(overlay._items),list(labels))
            self.assertEqual([run.text for run in overlay.runs[1::3]],["7","9.8","5.2 / 31.7","采样中"])
            self.assertEqual([run.text for run in overlay.runs[2::3]],["W","FPS","GiB",""])
            for col in range(3):
                self.assertEqual(len({run.x for run in overlay.runs[col::3]}),1)
            self.assertTrue(all(run.right for run in overlay.runs[1::3]))
            self.assertTrue(all(not run.right for run in overlay.runs[2::3]))
            self.assertEqual(overlay._items["fps"].pixels,20)
            overlay.show(game,{**values,"fps":"100.1","low":"88.7","HWiNFO/power":"115 W"},placement)
            self.assertEqual(first,[(run.x,run.y) for run in overlay.runs])
            self.assertEqual(overlay.runs[-1].text,"FPS")

    def test_overlay_updates_only_visible_changed_cells(self):
        root = Mock()
        root.winfo_fpixels.return_value = 96
        root.winfo_screenwidth.return_value = 1920
        root.winfo_screenheight.return_value = 1080
        overlay = Overlay(root)
        placement = Placement(size=14)
        face = Mock()
        face.measure.side_effect = lambda text: 8*len(text)
        face.metrics.return_value = 18
        game = GameWindow(1,0,0,180,60,2)
        values = {"fps":"100.0","low":"98.2","ms":"10.0"}
        with patch("standalone.font.Font",return_value=face), patch("standalone.GameSurface") as factory:
            surface = factory.return_value
            surface.parent = game.hwnd
            overlay.layout(set(),dict.fromkeys(values,"Test"),placement)
            overlay.show(game,values,placement)
            surface.geometry = factory.call_args.args[1]
            self.assertEqual(overlay.runs[-1].text,"另有 2 项")
            surface.paint.reset_mock()
            values["low"] = "77.0"
            overlay.show(game,values,placement)
            surface.paint.assert_not_called()
            values["fps"] = "9.9"
            overlay.show(game,values,placement)
            surface.paint.assert_called_once_with(overlay.runs,[(overlay._cells["fps"][0],overlay._items["fps"])])
            values["fps"] = "采样中"
            overlay.show(game,values,placement)
            self.assertEqual([run.text for _,run in surface.paint.call_args.args[1]],["采样中",""])
            overlay.show(GameWindow(1,0,0,640,480,2),values,placement)
            surface.paint.assert_called_with(overlay.runs)
            self.assertEqual(overlay.runs[4].text,"77.0")

    def test_driver_abi(self):
        self.assertEqual(c.sizeof(ClockOffset), 24)
        self.assertEqual(c.sizeof(Profile), 4116)
        self.assertEqual(c.sizeof(Application), 12296)
        self.assertEqual(Setting.current.offset, 8220)
        self.assertEqual(c.sizeof(Setting), 12320)

    def test_primary_swapchain_foreground_and_expiry(self):
        frames = FrameStats()
        for pid, chain, count, ms in [(10, "a", 60, 16), (10, "b", 3, 300), (20, "c", 20, 50)]:
            for n in range(count):
                frames.record({"Application": f"Game{pid}.exe", "ProcessID": str(pid), "SwapChainAddress": chain,
                               "TimeInSeconds": str(n*ms/1000), "msBetweenPresents": str(ms)}, 5)
        self.assertEqual(frames.snapshot(6), (10, 62.5, 16, None))
        self.assertEqual(frames.snapshot(6, 20), (20, 20, 50, None))
        self.assertEqual(frames.latest(6, 20)[-1], "Game20.exe")
        self.assertEqual(frames.latest(6, 10)[-1], "Game10.exe")
        self.assertIsNone(frames.snapshot(6, 30))
        self.assertIsNone(frames.snapshot(8))

    def test_low_warmup_tail_expiry_and_restart(self):
        frames = FrameStats()
        def add(i, ms):
            stamp = i / 10
            frames.record(dict(Application="Game.exe", ProcessID="1", SwapChainAddress="a", TimeInSeconds=stamp,
                               msBetweenPresents=ms), stamp)
        for i in range(300):
            add(i, 200 if 10 <= i < 14 else 100)
        self.assertIsNone(frames.snapshot(29.9)[3])
        add(300, 100)
        self.assertEqual(frames.snapshot(30), (1, 10, 100, 5))
        for i in range(301, 331):
            add(i, 100)
        self.assertEqual(frames.snapshot(33), (1, 10, 100, 10))
        add(400, 100)
        self.assertIsNone(frames.snapshot(40)[3])

    def test_no_synthetic_frames(self):
        frames = FrameStats()
        row = {"ProcessID": "1", "SwapChainAddress": "a", "TimeInSeconds": "2", "msBetweenPresents": "0"}
        frames.record(row, 2)
        self.assertIsNone(frames.snapshot(2))
        with self.assertRaisesRegex(ValueError, "无效帧时间"):
            frames.record(dict(row, msBetweenPresents="nan"), 2)

    def test_low_toggled_during_capture_starts_new_window(self):
        frames = FrameStats()
        for stamp in range(80):
            if stamp == 40:
                frames.enable_low(False)
            if stamp == 45:
                frames.enable_low(True)
            frames.record(dict(Application="Game.exe", ProcessID="1", SwapChainAddress="a",
                               TimeInSeconds=stamp, msBetweenPresents=100), stamp)
            expected = 10 if 30 <= stamp < 40 or stamp >= 75 else None
            self.assertEqual(frames.snapshot(stamp)[3], expected)
            if 40 <= stamp < 45:
                self.assertFalse(frames.chains[1, "a"].thirty)

    def test_disabled_sensors_are_not_queried(self):
        gpu = Mock()
        gpu.utilization.return_value = 35
        with (patch("standalone.CpuUsage.read") as cpu, patch("standalone.physical_memory") as ram,
              patch("standalone.private_working_set") as game):
            values = OverlayMetrics(Mock()).read(10, 42, gpu, {"gpu"})
        self.assertEqual(values, {"gpu": "35%"})
        for unused in (cpu, ram, game, gpu.temperature, gpu.memory, gpu.clocks, gpu.estimate_watts, gpu.precise.watts):
            unused.assert_not_called()

    def test_monitor_names_and_profile_selection(self):
        self.assertEqual(unique_names(["Game.exe","GAME.EXE","B.exe"]), ("Game.exe","B.exe"))
        ui = Mock()
        Studio.target_changed(ui)
        ui.stop_capture.assert_not_called()
        ui.action.assert_not_called()

    def test_memory_clock_reads_current_memory_domain(self):
        gpu = Mock()
        gpu.clocks.return_value = [0]*10 + [1,12345000]
        self.assertEqual(OverlayMetrics(Mock()).read(10,None,gpu,{"memclock"}),{"memclock":"12345 MHz"})
        gpu.clocks.assert_called_once_with()

    def test_visible_editor_samples_memory_clock_between_sensor_ticks(self):
        gpu = Mock()
        gpu.clocks.side_effect = [[0]*10 + [1,mhz*1000] for mhz in (15001,14986)]
        metrics = OverlayMetrics(Mock())
        metrics.read(10,None,gpu,set())
        for stamp,mhz in [(10.2,15001),(10.8,15001),(11.2,14986)]:
            self.assertEqual(metrics.read(stamp,None,gpu,{"memclock"})["memclock"],f"{mhz} MHz")
        self.assertEqual(gpu.clocks.call_count,2)

    def test_nonuniform_curve_and_global_offsets_are_displayed_separately(self):
        ui=Mock()
        ui.values={k:Mock() for k in ("core","memory","power")}
        ui.gpu.tune.return_value=Mock(core=Mock(offset=0,minimum=-500,maximum=500),
            memory=MemoryOffset(1000,-502,3000), watts=300,limits=(250,300),fans=(32,31))
        ui.fan_id.get.return_value="0"
        points = (Point(0, 450000, 210000, 0), Point(91, 1020000, 3187000, 300000))
        ui.show_core_node.side_effect = lambda uv: Studio.show_core_node(ui, uv)
        ui.selected_core_uv = 1020000
        Studio.read_tuning(ui,points)
        ui.values["core"].set.assert_called_once_with("0")
        ui.values["memory"].set.assert_called_once_with("+1000")
        ui.curve_editor.display_memory.assert_called_once_with(ui.memory_tuning)
        self.assertIn("显存 -502 至 +3000 MHz",ui.ranges.set.call_args.args[0])
        summary=ui.vf_readback.set.call_args.args[0]
        self.assertIn("+0 至 +300 MHz",summary)
        self.assertIn("1/2",summary)
        self.assertIn("1020 mV · 已读回 +300 MHz · 目标 3187 MHz",ui.core_node.set.call_args.args[0])
        with patch("standalone.curve_tables", return_value=(points,None)):
            ui.curve_editor.dirty.return_value = True
            Studio.read_tuning(ui)
            ui.curve_editor.display_points.assert_not_called()
            ui.curve_editor.dirty.return_value = False
            Studio.read_tuning(ui)
            ui.curve_editor.display_points.assert_called_once_with(points)

    def test_curve_selection_keeps_draft_separate_until_readback(self):
        editor = Mock(selected=1)
        editor.points = (Point(0, 450000, 210000, 0), Point(91, 1020000, 3187000, 300000))
        editor.offsets = [0,285000]
        editor.value.get.return_value = "3172"
        CurveEditor.select(editor,1)
        self.assertIn("草稿偏移 +285 MHz", editor.detail.set.call_args.args[0])
        editor.studio.show_core_node.assert_called_once_with(1020000)
        confirmed = (editor.points[0], Point(91,1020000,3172000,285000))
        editor.display_points.side_effect = lambda points: CurveEditor.display_points(editor, points)
        CurveEditor.load_points(editor, confirmed)
        editor.studio.read_tuning.assert_called_once_with(confirmed)
        self.assertEqual(editor.offsets, [0,285000])
        editor.select.assert_called_once_with(1)

    def test_memory_slider_checks_display_units_before_any_write(self):
        gpu=Mock()
        gpu.memory_offset.return_value=MemoryOffset.from_nvml(
            Mock(offset=2000,minimum=-2000,maximum=6000),Mock(device_id=0x2c0510de,subsystem=0x205c10de))
        GPU.set_memory_offset(gpu,"+1000")
        for text in ("-503","+3001","9.7"):
            with self.assertRaises(ValueError):
                GPU.set_memory_offset(gpu,text)
        gpu.set_value.assert_not_called()
        for text,raw in (("+985",1970),("-502",-1004),("3000",6000),("0",0)):
            GPU.set_memory_offset(gpu,text)
            gpu.set_value.assert_called_with("memory",raw)

    def test_memory_offset_preserves_odd_nvml_offsets_and_device_limits(self):
        gpu=Mock()
        setting=MemoryOffset.from_nvml(Mock(offset=-3,minimum=-15,maximum=21),Mock(device_id=0,subsystem=0))
        self.assertEqual((setting.text,setting.minimum,setting.maximum),("-1.5",-7,10))
        gpu.memory_offset.return_value=setting
        GPU.set_memory_offset(gpu,setting.text)
        gpu.set_value.assert_not_called()

    def test_adding_exe_reconfigures_only_active_monitor(self):
        for active in (False, True):
            ui = Mock(targets=("A.exe", "Steam.exe"), steam_targets=("Steam.exe",),
                      capture=object() if active else None)
            ui.update_targets.side_effect = lambda: Studio.update_targets(ui)
            ui.exe.get.return_value = "Steam.exe"
            with patch("standalone.monitor_targets",return_value=("A.exe","B.exe")):
                Studio.add_targets(ui,("B.exe",))
                Studio.add_targets(ui,("b.exe",))
            self.assertEqual(ui.stop_capture.call_count,int(active))
            self.assertEqual(ui.start_capture.call_count,int(active))
            ui.selector.configure.assert_called_once_with(values=("A.exe","B.exe","Steam.exe"))

    def test_refresh_steam_replaces_uninstalled_targets_and_preserves_manual(self):
        ui = Mock(manual_targets=("Manual.exe",), targets=("Manual.exe","Old.exe"), capture=None)
        ui.update_targets.side_effect = lambda: Studio.update_targets(ui)
        ui.exe.get.return_value = "Old.exe"
        with patch("standalone.steam_root"), patch("standalone.discover_steam", return_value=("New.exe",)):
            Studio.refresh_steam(ui)
        self.assertEqual(ui.targets, ("Manual.exe", "New.exe"))
        ui.exe.set.assert_called_once_with("Manual.exe")
        ui.read_profile.assert_called_once()
