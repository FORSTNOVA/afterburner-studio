import json
import os
from pathlib import Path
import subprocess
import sys
import unittest
from unittest.mock import Mock, patch

import profile_manager as manager
from standalone import Studio
from windows_startup import _TASK_VALIDATION, Startup, configure, query, startup_slot


class RegisteredTaskTests(unittest.TestCase):
    """Run the real PowerShell validator without registering or modifying any task."""

    def validate(self, trigger, principal="$sid", change=""):
        # Translate a well-known identity locally so this test is language independent.
        script = _TASK_VALIDATION + r"""
$ErrorActionPreference = 'Stop'
[Console]::OutputEncoding = [Text.UTF8Encoding]::new($false)
$sid = 'S-1-5-18'
$user = [Security.Principal.SecurityIdentifier]::new($sid).Translate([Security.Principal.NTAccount]).Value
$source = 'AfterburnerStudio.Logon'
$def = @{
    RegistrationInfo = @{Source=$source}
    Actions = @{1=@{Type=0}}
    Triggers = @{1=@{Type=9}}
    Principal = @{LogonType=3; RunLevel=1}
    XmlText = "<Task><Principals><Principal><UserId>PRINCIPAL_ID</UserId></Principal></Principals>
               <Triggers><LogonTrigger><UserId>TRIGGER_ID</UserId></LogonTrigger></Triggers></Task>"
}
CHANGE_DEFINITION
Assert-StudioDefinition $def
Write-Output 'accepted'
"""
        script = script.replace("PRINCIPAL_ID", principal).replace("TRIGGER_ID", trigger)
        script = script.replace("CHANGE_DEFINITION", change)
        shell = Path(os.environ["SystemRoot"]) / "System32/WindowsPowerShell/v1.0/powershell.exe"
        return subprocess.run([shell, "-NoProfile", "-NonInteractive", "-Command", script],
                              capture_output=True, text=True, encoding="utf8", timeout=15,
                              creationflags=subprocess.CREATE_NO_WINDOW)

    def test_same_user_before_and_after_task_scheduler_normalization(self):
        for principal, trigger in (("$sid", "$sid"), ("$sid", "$user"), ("$user", "$sid")):
            with self.subTest(principal=principal, trigger=trigger):
                result = self.validate(trigger, principal)
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertEqual(result.stdout.strip(), "accepted")

    def test_empty_unknown_and_foreign_users_are_rejected(self):
        for trigger, principal, detail in (
            ("", "$sid", "未指定账户"),
            ("S-1-5-19", "$sid", "登录触发器的账户与当前 Windows 账户不一致"),
            ("$user", "S-1-5-19", "自启任务的账户与当前 Windows 账户不一致"),
            (r".\StudioNonexistent41", "$sid", "无法解析"),
        ):
            with self.subTest(trigger=trigger, principal=principal):
                result = self.validate(trigger, principal)
                self.assertNotEqual(result.returncode, 0)
                self.assertIn(detail, result.stderr)
                self.assertNotIn("CategoryInfo", result.stderr)

    def test_same_user_still_requires_own_logon_task_and_privileges(self):
        for change, detail in (
            ("$def.RegistrationInfo.Source = 'Other'", "同名任务"),
            ("$def.Actions[1].Type = 5", "启动程序操作"),
            ("$def.Triggers[1].Type = 8", "登录触发器"),
            ("$def.Principal.LogonType = 5", "登录类型"),
            ("$def.Principal.RunLevel = 0", "运行权限"),
        ):
            with self.subTest(change=change):
                result = self.validate("$user", change=change)
                self.assertNotEqual(result.returncode, 0)
                self.assertIn(detail, result.stderr)


class TaskTests(unittest.TestCase):
    def test_only_explicit_slots_allow_tuning(self):
        self.assertIsNone(startup_slot(["--startup"]))
        for n in range(1, 6):
            self.assertEqual(startup_slot(["--startup", str(n)]), n)
        for bad in ([], ["1"], ["--startup", "0"], ["--startup", "1", "2"],
                    ["--startup", "-1"], ["--startup", "6"], ["--startup", "01"]):
            with self.assertRaises(ValueError):
                startup_slot(bad)

    def test_development_script_cannot_register_itself(self):
        with patch.object(sys, "frozen", False, create=True), patch("windows_startup._run") as run:
            with self.assertRaisesRegex(RuntimeError, "正式 EXE"):
                configure(True, 1)
            run.assert_not_called()

    @patch("windows_startup.subprocess.run")
    def test_readback_uses_fixed_exe_and_slot_in_data(self, run):
        path = r"D:\Test & Folder\独立版\AfterburnerStudio.exe"
        run.return_value = Mock(returncode=0, stdout=json.dumps(
            {"enabled": True, "path": path, "arguments": "--startup 3"}).encode())
        with patch.object(sys, "executable", path), patch.object(sys, "frozen", True, create=True):
            self.assertEqual(configure(True, 3), Startup(True, 3, Path(path)))
        self.assertEqual(run.call_args.kwargs["env"]["STUDIO_ARGS"], "--startup 3")
        self.assertEqual(run.call_args.kwargs["env"]["STUDIO_EXE"], path)
        self.assertNotIn(path, run.call_args.args[0][-1])

    @patch("windows_startup.subprocess.run")
    def test_monitor_only_and_removed(self, run):
        run.return_value = Mock(returncode=0, stdout=json.dumps(
            {"enabled": True, "path": sys.executable, "arguments": "--startup"}).encode())
        with patch.object(sys, "frozen", True, create=True):
            self.assertIsNone(configure(True, None).slot)
            self.assertEqual(run.call_args.kwargs["env"]["STUDIO_ARGS"], "--startup")
            run.return_value.stdout = b"null"
            self.assertEqual(configure(False, None), Startup(False, None, None))
            self.assertEqual(run.call_args.kwargs["env"]["STUDIO_OPERATION"], "remove")

    @patch("windows_startup.subprocess.run")
    def test_scheduler_errors_are_visible_and_mismatch_rejected(self, run):
        run.return_value = Mock(returncode=1, stderr=b"denied")
        with self.assertRaisesRegex(RuntimeError, "denied"):
            query()
        run.return_value = Mock(returncode=0, stdout=json.dumps(
            {"enabled": True, "path": sys.executable, "arguments": "--startup 2"}).encode())
        with patch.object(sys, "frozen", True, create=True):
            with self.assertRaisesRegex(RuntimeError, "读回"):
                configure(True, 3)
            with self.assertRaisesRegex(RuntimeError, "仍存在"):
                configure(False, None)


class LoginTests(unittest.TestCase):
    def test_tray_only_does_not_call_gpu_or_load_a_slot(self):
        app = Mock()
        with patch("profile_manager.apply_at_login") as apply:
            Studio.start_in_tray(app, ["--startup"])
            apply.assert_not_called()
        app.gpu.tune.assert_not_called()
        app.tray.hide.assert_called_once_with()

    @patch("standalone.user32.GetAsyncKeyState", return_value=0x8000)
    def test_holding_shift_explicitly_skips_tuning(self, key):
        app = Mock()
        with patch("profile_manager.apply_at_login") as apply:
            Studio.start_in_tray(app, ["--startup", "2"])
            apply.assert_not_called()
        self.assertIn("Shift", app.status.set.call_args.args[0])
        app.tray.hide.assert_called_once_with()

    @patch("profile_manager.windows_startup.query")
    def test_disabled_mismatched_or_missing_slot_never_writes(self, query_task):
        app = Mock()
        for cfg in (Startup(False, None, None), Startup(True, 3, Path(sys.executable)),
                    Startup(True, 2, Path("old.exe"))):
            query_task.return_value = cfg
            with self.assertRaises(RuntimeError):
                manager.apply_at_login(app, 2)
        query_task.return_value = Startup(True, 2, Path(sys.executable))
        with patch("profile_manager.load_slots", return_value={}):
            with self.assertRaisesRegex(ValueError, "找不到"):
                manager.apply_at_login(app, 2)
        app.gpu.tune.assert_not_called()

    def test_only_configured_slot_and_readback(self):
        app = Mock(curve_editor=None)
        selected = Mock()
        selected.name = "日常"
        selected.settings.curve = list(range(127))
        app.gpu.tune.return_value = selected.settings
        with patch("standalone.user32.GetAsyncKeyState", return_value=0), \
                patch("profile_manager.windows_startup.query", return_value=Startup(True, 3, Path(sys.executable))), \
                patch("profile_manager.load_slots", return_value={1: Mock(), 3: selected}), \
                patch("profile_manager.asdict", return_value={"profile": 3}):
            Studio.start_in_tray(app, ["--startup", "3"])
        app.gpu.tune.assert_called_once_with("profile-apply", {"profile": 3})
        app.read_tuning.assert_called_once_with()
        app.tray.hide.assert_called_once_with()
        self.assertIn("127", app.status.set.call_args.args[0])

    def test_editor_drafts_and_scans_block_writes(self):
        app = Mock()
        for phase, dirty in (("running", False), ("stopping", False), ("idle", True)):
            app.curve_editor.phase = phase
            app.curve_editor.dirty.return_value = dirty
            with self.assertRaises((RuntimeError, ValueError)):
                manager.apply_profile(app, 3, Mock())
        app.gpu.tune.assert_not_called()

    def test_active_slot_delete_and_unconfirmed_overwrite_do_not_save(self):
        ctrl = manager.ProfileManager.__new__(manager.ProfileManager)
        ctrl.startup = Startup(True, 3, Path(sys.executable))
        ctrl.app = Mock(curve_editor=None)
        ctrl.slots = {3: Mock()}
        with patch("profile_manager.write_slot") as write, \
                patch("profile_manager.messagebox.askyesno", return_value=False) as ask:
            with self.assertRaisesRegex(ValueError, "自启"):
                ctrl.delete_slot(3)
            ctrl.save_slot(3, "改名")
            self.assertIn("登录", ask.call_args.args[1])
            write.assert_not_called()
            ctrl.app.gpu.tune.assert_not_called()

    def test_automatic_tuning_cannot_be_enabled_without_confirmation(self):
        ctrl = Mock()
        ctrl.slots = {2: Mock()}
        ctrl.slots[2].settings.preview.return_value = ("core", "fans")
        with patch("profile_manager.messagebox.askyesno", return_value=False), \
                patch("profile_manager.asdict", return_value={"slot": 2}):
            manager.ProfileManager.save_startup(ctrl, True, 2)
        ctrl.app.gpu.tune.assert_called_once_with("profile-check", {"slot": 2})
        ctrl._schedule.assert_not_called()
        ctrl.show_startup.assert_called_once_with(ctrl.startup)

    def test_failed_driver_preflight_cannot_schedule(self):
        ctrl = Mock()
        ctrl.slots = {3: Mock()}
        ctrl.app.gpu.tune.side_effect = ValueError("VF 节点不匹配")
        with patch("profile_manager.asdict", return_value={"slot": 3}), self.assertRaisesRegex(ValueError, "VF"):
            manager.ProfileManager.save_startup(ctrl, True, 3)
        ctrl._schedule.assert_not_called()
