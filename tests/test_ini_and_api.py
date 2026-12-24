import hashlib
import http.client
import json
import math
import shutil
import struct
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from ini_store import Ini, ab_color, rtss_read, rtss_write
from server import EXCLUSIONS_API, StudioServer
from studio import AB_CFG, RT_CFG, Config, EXES, decode_vf_curve, encode_vf_curve


class Copies(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.ab = Path(shutil.copyfile(AB_CFG, self.root / AB_CFG.name))
        profiles = self.root / "Profiles"
        profiles.mkdir()
        self.rt = Path(shutil.copyfile(RT_CFG, profiles / RT_CFG.name))
        gpu, = AB_CFG.parent.glob("VEN_10DE*.cfg")
        self.gpu = Path(shutil.copyfile(gpu, self.root / gpu.name))
        self.config = Config(self.ab, self.rt, self.root / "backups")


class IniTests(Copies):
    def test_real_vf_roundtrip(self):
        doc = Ini(self.gpu)
        for section in ("Profile1", "Defaults"):
            with self.subTest(section=section):
                original = doc.get(section, "VFCurve")
                curve = decode_vf_curve(original)
                self.assertEqual((curve["version"], curve["count"], curve["flags"]), (0x20000, 127, 0))
                offsets = [p["offset"] for p in curve["points"]]
                self.assertEqual(encode_vf_curve(original, offsets), original)
                self.assertEqual(encode_vf_curve(original.lower(), offsets), original.lower())

    def test_invalid_vf_data(self):
        raw = struct.pack("<3I3f", 0x20000, 1, 0, 925, 2600, 0)
        for invalid in ("xx", raw.hex()[:-1], raw[:-1].hex(), bytes(24).hex(),
                        struct.pack("<3I", 0x20000, 0, 0).hex(), raw.hex() + "  "):
            with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                decode_vf_curve(invalid)
        for offsets in ([], [True], [None], [float("nan")], [float("inf")], [-1501], [1501]):
            with self.subTest(offsets=offsets), self.assertRaises(ValueError):
                encode_vf_curve(raw.hex(), offsets)

    def test_real_ini_bytes(self):
        for path, section, key, value in [(self.ab, "Settings", "ShowOSDTime", "0"),
                                           (self.rt, "OSD", "BaseColor", "00112233")]:
            doc = Ini(path)
            self.assertEqual(doc.bytes(), path.read_bytes())
            old = f"{key}={doc.get(section, key)}".encode()
            self.assertEqual(doc.original.count(old), 1)
            doc.set(section, key, value)
            path.write_bytes(doc.bytes())
            self.assertEqual(path.read_bytes(), doc.original.replace(old, f"{key}={value}".encode()))

    def test_comments_new_key_encoding_and_eof(self):
        path = self.root / "special.cfg"
        original = "; 示例\r\n[First]\r\n  Color = AA  ; color\n\n[Last]\r\nVFCurve=0123456789"
        path.write_bytes(original.encode("mbcs"))
        doc = Ini(path)
        doc.set("First", "Color", "BB")
        doc.set("First", "Group", "显卡")
        self.assertEqual(doc.bytes(), original.replace("AA", "BB").replace("[Last]", "Group=显卡\r\n[Last]").encode("mbcs"))
        doc.set("Last", "New", "1")
        self.assertTrue(doc.bytes().endswith(b"0123456789\r\nNew=1\r\n"))

    def test_empty_value_preserves_inline_comment(self):
        self.rt.write_bytes(b"[OSD]\r\nGroup=  ; keep this\r\n")
        doc = Ini(self.rt)
        self.assertEqual(doc.get("OSD", "Group"), "")
        doc.set("OSD", "Group", "FPS")
        self.assertEqual(doc.bytes(), b"[OSD]\r\nGroup=FPS  ; keep this\r\n")

    def test_exclusion_preserves_utf16_byte_order_and_comments(self):
        path = self.rt.parent / "测试工具.exe.cfg"
        body = "; 测试\r\n[Hooking]\r\nEnableHooking = 1  ; 保留"
        for bom, encoding in ((b"\xff\xfe", "utf-16-le"), (b"\xfe\xff", "utf-16-be")):
            with self.subTest(encoding=encoding):
                original = bom + body.encode(encoding)
                path.write_bytes(original)
                backup = self.config.change_exclusions(dict(action="add", exes=[path.stem], restartRtss=False))
                self.assertEqual((backup / path.name).read_bytes(), original)
                self.assertEqual(path.read_bytes(), bom + body.replace("1", "0").encode(encoding))

    def test_colors(self):
        for order, encoded in [("bgr", "563412h"), ("rgb", "123456h")]:
            self.assertEqual(ab_color("#123456", order), encoded)
            self.assertEqual(ab_color(encoded, order), "#123456")
        for alpha in ("00", "80", "FF"):
            self.assertEqual(rtss_read(alpha + "ABCDEF"), "#ABCDEF")
            self.assertEqual(rtss_write("#123456", alpha + "ABCDEF"), alpha + "123456")
        with self.assertRaises(ValueError):
            rtss_read("ABCDEF")


class Api(Copies):
    def setUp(self):
        super().setUp()
        self.admin = True
        self.running = True
        self.reload_ab = Mock()
        self.server = StudioServer(("127.0.0.1", 0), self.config, lambda: self.admin,
                                   status=lambda: {"afterburner": self.running, "rtss": False},
                                   reload_ab=self.reload_ab)
        thread = threading.Thread(target=self.server.serve_forever, kwargs={"poll_interval": .02})
        thread.start()
        self.addCleanup(self.server.server_close)
        self.addCleanup(thread.join)
        self.addCleanup(self.server.shutdown)

    def request(self, path, data=None, headers=None):
        conn = http.client.HTTPConnection("127.0.0.1", self.server.server_port, timeout=10)
        try:
            conn.request("GET" if data is None else "POST", path,
                         None if data is None else json.dumps(data),
                         headers if headers is not None else {"Content-Type": "application/json"})
            response = conn.getresponse()
            return response.status, json.loads(response.read())
        finally:
            conn.close()

    def payload(self):
        self.state = self.config.load()[3]
        return dict(revision=self.state["revision"], settings={}, rtss={}, sources={}, order=None, restart=[])

    def post_exclusions(self, payload):
        return self.request(EXCLUSIONS_API, payload, {"Content-Type": "application/json",
                                                     "Origin": f"http://127.0.0.1:{self.server.server_port}"})

    def test_add_exclusion_and_read_state(self):
        path = self.rt.parent / "smartvpn_windows.exe.cfg"
        payload = dict(action="add", exes=[path.stem], restartRtss=False)
        with patch("server.restart_apps") as restart:
            status, result = self.post_exclusions(payload)
            self.assertEqual(status, 200, result)
            self.assertEqual(path.read_bytes(), b"[Hooking]\r\nEnableHooking=0\r\n")
            self.assertIsNone(result["backup"])
            self.assertEqual(result["exclusions"], [dict(exe=path.stem, enableHooking=0, path=str(path))])
            self.assertEqual(self.request("/api/state")[1]["exclusions"], result["exclusions"])
            self.assertEqual(self.post_exclusions(payload), (status, result))
            restart.assert_not_called()

    def test_batch_exclusion_preserves_profiles_and_restarts_after_commit(self):
        directory = self.rt.parent
        one, two, three = [directory / name for name in ("smartvpn_windows.exe.cfg", "LM Studio.exe.cfg", "Gemini.exe.cfg")]
        original = b"\xef\xbb\xbf; Keep\n[hOOking]\n  enablehooking = 1 ; keep\n[OSD]\nZoom=2"
        without_section = b"[Framerate]\r\nLimit=30"
        two.write_bytes(original)
        three.write_bytes(without_section)
        def committed(names):
            self.assertEqual(names, ["rtss"])
            self.assertEqual(one.read_bytes(), b"[Hooking]\r\nEnableHooking=0\r\n")
            self.assertEqual(two.read_bytes(), original.replace(b"1 ;", b"0 ;"))
            self.assertEqual(three.read_bytes(), without_section + b"\r\n[Hooking]\r\nEnableHooking=0\r\n")
            backup, = self.config.backups.iterdir()
            self.assertEqual((backup / two.name).read_bytes(), original)
            self.assertEqual((backup / three.name).read_bytes(), without_section)
        with patch("server.restart_apps", side_effect=committed) as restart:
            status, result = self.post_exclusions(dict(action="add", exes=[one.stem, two.stem, three.stem,
                                                                          one.stem.upper()], restartRtss=True))
            self.assertEqual(status, 200, result)
            restart.assert_called_once()
        self.assertEqual(len(self.request("/api/state")[1]["exclusions"]), 3)

    def test_remove_exclusion_backs_up_entire_file_and_leaves_template(self):
        path = self.rt.parent / "smartvpn_windows.exe.cfg"
        original = b"[Hooking]\r\nEnableHooking=0\r\n[OSD]\r\nZoomRatio=2"
        path.write_bytes(original)
        templates = self.root / "ProfileTemplates"
        templates.mkdir()
        template = templates / path.name
        template.write_bytes(original)
        payload = dict(action="remove", exe=path.stem, restartRtss=True)
        with patch("server.restart_apps", side_effect=lambda names: self.assertFalse(path.exists())) as restart:
            status, result = self.post_exclusions(payload)
            self.assertEqual(status, 200, result)
            restart.assert_called_once_with(["rtss"])
            self.assertEqual(self.post_exclusions(payload)[0], 400)
            restart.assert_called_once()
        self.assertEqual(result["exclusions"], [])
        self.assertEqual((Path(result["backup"]) / path.name).read_bytes(), original)
        self.assertEqual(template.read_bytes(), original)

    def test_exclusion_validation_is_all_or_nothing(self):
        payload = dict(action="add", restartRtss=True)
        original = self.rt.read_bytes()
        with patch("server.restart_apps") as restart:
            for invalid in ("../Global", "foo/bar.exe", r"foo\bar.exe", "Global", "Config", "a..b.exe",
                            "a:b.exe", "NUL.exe", "bad?.exe", "game.exe\n", "a.exe.cfg", None):
                for request in (dict(payload, exes=["valid.exe", invalid]),
                                dict(action="remove", exe=invalid, restartRtss=True)):
                    with self.subTest(request=request):
                        self.assertEqual(self.post_exclusions(request)[0], 400)
            for invalid in (dict(payload, exes=[]), dict(payload, exes="valid.exe"),
                            dict(payload, exes=["valid.exe"], restartRtss=1)):
                self.assertEqual(self.post_exclusions(invalid)[0], 400)
            restart.assert_not_called()
        self.assertEqual(list(self.rt.parent.iterdir()), [self.rt])
        self.assertEqual(self.rt.read_bytes(), original)
        self.assertFalse(self.config.backups.exists())

    def test_exclusion_requires_admin_and_same_origin(self):
        for payload in (dict(action="add", exes=["valid.exe"], restartRtss=True),
                        dict(action="remove", exe="valid.exe", restartRtss=True)):
            self.admin = False
            status, body = self.post_exclusions(payload)
            self.assertEqual(status, 403)
            self.assertIn("start_admin.bat", body["error"])
            self.admin = True
            for origin in ({}, {"Origin": "https://example.invalid"}):
                self.assertEqual(self.request(EXCLUSIONS_API, payload, {"Content-Type": "application/json", **origin})[0], 403)
        self.assertEqual(list(self.rt.parent.iterdir()), [self.rt])
        self.assertFalse(self.config.backups.exists())

    def test_candidates_filter_and_recommendation(self):
        templates = self.root / "ProfileTemplates"
        templates.mkdir()
        for name in ("chrome.exe", "wallpaper64.exe"):
            (templates / (name + ".cfg")).write_bytes(b"[Hooking]\r\nEnableHooking\t= 0")
        (templates / "game.exe.cfg").write_bytes(b"[OSD]\r\nZoomRatio=2")
        (self.rt.parent / "game.exe.cfg").write_bytes(b"[Hooking]\r\nEnableHooking=1")
        rows = [dict(exe=name, title="测试窗口", Path=fr"C:\Apps\{name}") for name in
                ("game.exe", "SMARTVPN_WINDOWS.exe", "smartvpn_windows.exe", "Chrome.exe", "Wallpaper64.exe")]
        rows.append(dict(exe="system.exe", title="System", Path=r"C:\WINDOWS\System32\system.exe"))
        rows.append(dict(exe="other.exe", title="Other", Path=r"C:\WindowsTools\other.exe"))
        with patch("studio.run", return_value=json.dumps(rows)), patch.dict("os.environ", SystemRoot=r"C:\Windows"):
            status, data = self.request(EXCLUSIONS_API)
        self.assertEqual(status, 200, data)
        self.assertEqual(data["exclusions"], [])
        self.assertEqual(data["candidates"][0], dict(exe=rows[1]["exe"], title="测试窗口",
                                                    path=rows[1]["Path"], recommended=True))
        self.assertEqual([(r["exe"], r["recommended"]) for r in data["candidates"][1:]],
                         [("game.exe", False), ("other.exe", False)])
        self.assertEqual(self.post_exclusions(dict(action="remove", exe="game.exe", restartRtss=False))[0], 400)

    def test_exclusion_batch_failure_restores_new_and_existing_files(self):
        paths = [self.rt.parent / name for name in ("first.exe.cfg", "second.exe.cfg", "last.exe.cfg")]
        original = b"[OSD]\nSize=1"
        for path in paths[1:]:
            path.write_bytes(original)
        replace = Path.replace
        def fail_last(path, target):
            if target == paths[-1]:
                raise PermissionError("配置被占用")
            return replace(path, target)
        with patch.object(Path, "replace", fail_last), patch("server.restart_apps") as restart:
            status, data = self.post_exclusions(dict(action="add", exes=[p.stem for p in paths], restartRtss=True))
            self.assertEqual(status, 403, data)
            restart.assert_not_called()
        self.assertFalse(paths[0].exists())
        self.assertEqual([p.read_bytes() for p in paths[1:]], [original, original])

    def test_restart_failure_reports_saved_exclusion(self):
        payload = dict(action="add", exes=["smartvpn_windows.exe"], restartRtss=True)
        with patch("server.restart_apps", side_effect=OSError("启动失败")):
            status, data = self.post_exclusions(payload)
        self.assertEqual(status, 500)
        self.assertIn("已保存", data["error"])
        self.assertEqual(self.request("/api/state")[1]["exclusions"][0]["exe"], payload["exes"][0])

    def test_state_telemetry(self):
        status, state = self.request("/api/state")
        self.assertEqual(status, 200, state)
        self.assertTrue(state["isAdmin"])
        self.assertIn("rtss", state["processes"])
        self.assertEqual(len(state["profiles"]), 5)
        self.assertTrue(any(s["label"] == "帧率 FPS" for s in state["sources"]))
        self.assertEqual(state["rtss"]["BaseColor"], rtss_read(Ini(self.rt).get("OSD", "BaseColor")))
        status, result = self.request("/api/telemetry")
        self.assertEqual(status, 200, result)
        self.assertIn("RTX 5070 Ti", result["gpus"][0]["name"])
        self.assertGreater(float(result["gpus"][0]["limit"]), 0)

    def test_save_reorder_backup_and_conflict(self):
        ab, rt, gpu = (p.read_bytes() for p in (self.ab, self.rt, self.gpu))
        data = self.payload()
        ordered = [s["name"] for s in self.state["sources"] if s["ordered"]]
        data.update(order=list(reversed(ordered)), sources={"Framerate": {"Group": "游戏", "GraphColor": "#AB2040"}},
                    rtss={"Limit": 72, "FillColor": "#123456"})
        status, result = self.request("/api/save", data)
        self.assertEqual(status, 200, result)
        backup = Path(result["backup"])
        self.assertEqual((backup / self.ab.name).read_bytes(), ab)
        self.assertEqual((backup / self.rt.name).read_bytes(), rt)
        before = Ini(backup / self.ab.name).get("Settings", "Sources").split(",")
        after = Ini(self.ab).get("Settings", "Sources").split(",")
        self.assertEqual(sorted(after), sorted(before))
        self.assertEqual([a for a,b in zip(after,before) if b[1:] not in ordered],
                         [b for b in before if b[1:] not in ordered])
        result = self.config.load()[3]
        self.assertEqual([s["name"] for s in result["sources"] if s["ordered"]], data["order"])
        self.assertEqual(Ini(self.ab).get("Source Framerate", "Group"), "游戏")
        self.assertEqual(Ini(self.rt).get("Framerate", "Limit"), "72")
        self.assertEqual(Ini(self.rt).get("OSD", "FillColor")[2:], "123456")
        self.assertEqual(self.gpu.read_bytes(), gpu)
        self.assertEqual(self.request("/api/save", data)[0], 409)

    def test_benchmark_hotkeys_in_state(self):
        doc = Ini(self.ab)
        for begin, end, expected in [
            ("00080021h", "00080022h", ("PageUp", "PageDown")),
            ("000C0021h", "00000000h", ("Alt + PageUp", "未设置")),
            ("00030078h", "00000000h", ("Ctrl + Shift + F9", "未设置")),
            ("00000000h", "00000041h", ("未设置", "A")),
        ]:
            with self.subTest(begin=begin, end=end):
                doc.set("Settings", "BeginRecordHotkey", begin)
                doc.set("Settings", "EndRecordHotkey", end)
                self.ab.write_bytes(doc.bytes())
                status, state = self.request("/api/state")
                self.assertEqual(status, 200, state)
                settings = state["settings"]
                self.assertEqual((settings["BeginRecordHotkey"], settings["EndRecordHotkey"]), expected)

        doc.set("Settings", "BeginRecordHotkey", "invalid")
        self.ab.write_bytes(doc.bytes())
        with self.assertRaisesRegex(ValueError, "BeginRecordHotkey.*invalid"):
            self.config.load()

    def test_rtss_own_framerate_switch(self):
        original_ab = self.ab.read_bytes()
        doc = Ini(self.rt)
        doc.set("OSD", "EnableStat", "0")
        self.rt.write_bytes(doc.bytes())
        status, state = self.request("/api/state")
        self.assertEqual(status, 200, state)
        self.assertEqual(state["rtss"]["EnableStat"], 0)
        data = self.payload()
        data["rtss"] = {"EnableStat": 2}
        self.assertEqual(self.request("/api/save", data)[0], 400)
        data["rtss"]["EnableStat"] = 1
        self.assertEqual(self.request("/api/save", data)[0], 200)
        self.assertEqual(Ini(self.rt).get("OSD", "EnableStat"), "1")
        self.assertEqual(self.request("/api/state")[1]["rtss"]["EnableStat"], 1)
        self.assertEqual(self.ab.read_bytes(), original_ab)

    def write_source_fixture(self):
        original = (b"[Settings]\r\n  Sources = -Unknown A,-Framerate Max,+Plugin,+Framerate  ; keep\r\n"
                    b"BeginRecordHotkey=00000000h\r\nEndRecordHotkey=00000000h\r\n"
                    b"[Source Framerate Max]\r\nShowInOSD=0\r\n"
                    b"[Source Framerate]\r\nGroup=FPS\r\n[Source Unordered]\r\nGroup=Other")
        self.ab.write_bytes(original)
        return original

    def test_show_in_osd_activates_source(self):
        original = self.write_source_fixture()
        data = self.payload()
        data["sources"] = {"Framerate Max": {"ShowInOSD": 1}}
        self.assertEqual(self.request("/api/save", data)[0], 200)
        expected = original.replace(b"-Framerate Max", b"+Framerate Max").replace(b"ShowInOSD=0", b"ShowInOSD=1")
        self.assertEqual(self.ab.read_bytes(), expected)

    def test_explicit_active_with_order(self):
        original = self.write_source_fixture()
        data = self.payload()
        data.update(order=["Framerate", "Framerate Max"], sources={
            "Framerate": {"ShowInOSD": 1, "active": False}, "Framerate Max": {"active": True}})
        self.assertEqual(self.request("/api/save", data)[0], 200)
        expected = original.replace(b"-Framerate Max,+Plugin,+Framerate ", b"-Framerate,+Plugin,+Framerate Max ")
        self.assertEqual(self.ab.read_bytes(), expected.replace(b"Group=FPS\r\n", b"Group=FPS\r\nShowInOSD=1\r\n"))
        _, state = self.request("/api/state")
        self.assertEqual([(s["name"], s["active"]) for s in state["sources"] if s["ordered"]],
                         [("Framerate", False), ("Framerate Max", True)])

    def test_active_only(self):
        original = self.write_source_fixture()
        data = self.payload()
        data["sources"] = {"Framerate": {"active": False}}
        self.assertEqual(self.request("/api/save", data)[0], 200)
        self.assertEqual(self.ab.read_bytes(), original.replace(b"+Framerate ", b"-Framerate "))

    def test_invalid_active_no_writes(self):
        original = self.write_source_fixture()
        data = self.payload()
        for name, active in [("Unordered", False), ("Framerate", 1), ("Framerate", None)]:
            with self.subTest(name=name, active=active):
                data["sources"] = {name: {"active": active}}
                self.assertEqual(self.request("/api/save", data)[0], 400)
        self.assertEqual(self.ab.read_bytes(), original)
        self.assertFalse(self.config.backups.exists())

    def test_forbidden_no_writes(self):
        self.admin = False
        before = [p.read_bytes() for p in (self.ab, self.rt)]
        status, reason = self.request("/api/save", self.payload())
        self.assertEqual(status, 403)
        self.assertIn("start_admin.bat", reason["error"])
        self.assertEqual(before, [p.read_bytes() for p in (self.ab, self.rt)])
        self.assertFalse(self.config.backups.exists())

    def test_validation_and_origin(self):
        data = self.payload()
        data["sources"] = {"Framerate": {"Group": "a\r\nInjected=1"}}
        self.assertEqual(self.request("/api/save", data)[0], 400)
        self.assertEqual(self.request("/api/profile/apply", {"number": True})[0], 400)
        self.assertEqual(self.request("/api/save", data, {"Origin": "https://example.invalid"})[0], 403)
        self.assertFalse(self.config.backups.exists())

    def test_restart_only_after_save(self):
        data = self.payload()
        data.update(restart=["rtss"], rtss={"Limit": 72})
        def verify_restart(names):
            self.assertEqual(names, ["rtss"])
            self.assertEqual(Ini(self.rt).get("Framerate", "Limit"), "72")
            self.assertTrue(next(self.config.backups.iterdir()).is_dir())
        with patch("server.restart_apps", side_effect=verify_restart) as restart:
            self.assertEqual(self.request("/api/save", data)[0], 200)
            restart.assert_called_once()

    def test_failed_telemetry_reports_error(self):
        def unavailable():
            raise FileNotFoundError("nvidia-smi.exe")
        self.server.sensors = unavailable
        status, body = self.request("/api/telemetry")
        self.assertEqual(status, 500)
        self.assertIn("nvidia-smi.exe", body["error"])

    def profile_payload(self):
        return dict(number=1, fields={}, offsets=None, applyAfterSave=False,
                    profileRevision=hashlib.sha256(self.gpu.read_bytes()).hexdigest())

    def test_profile_save_preserves_bytes_and_applies_after_commit(self):
        doc = Ini(self.gpu)
        status, state = self.request("/api/state")
        self.assertEqual(status, 200)
        self.assertEqual(state["defaultsCurve"], decode_vf_curve(doc.get("Defaults", "VFCurve")))
        defaults = {k: int(doc.get("Defaults", k)) for k in ("CoreClkBoost", "MemClkBoost", "PowerLimit", "FanMode", "FanSpeed")}
        self.assertEqual(state["defaults"], dict(defaults, vfCurve=state["defaultsCurve"]))
        curve = state["profiles"][0]["vfCurve"]
        offsets = [p["offset"] for p in curve["points"]]
        offsets[4] = 22.5
        data = self.profile_payload()
        self.assertEqual(data["profileRevision"], state["profileRevision"])
        core = math.floor(sum(offsets) / len(offsets) * 1000 + 0.5)
        data.update(fields={"CoreClkBoost": core}, offsets=offsets, applyAfterSave=True)
        original_curve = doc.get("Profile1", "VFCurve")
        raw = bytearray.fromhex(original_curve)
        struct.pack_into("<f", raw, 20 + 4 * 12, offsets[4])
        start = doc.original.index(b"[Profile1]")
        unchanged, section = doc.original[:start], doc.original[start:]
        expected = unchanged + section.replace(original_curve.encode(), raw.hex().upper().encode(), 1).replace(
            b"CoreClkBoost=" + doc.get("Profile1", "CoreClkBoost").encode(),
            f"CoreClkBoost={core}".encode(), 1)
        applied = []
        self.reload_ab.side_effect = lambda: applied.append(("reload", self.gpu.read_bytes()))
        def apply(number):
            applied.append((number, self.gpu.read_bytes()))
        self.server.apply = apply
        status, result = self.request("/api/profile/save", data)
        self.assertEqual(status, 200, result)
        self.assertEqual(result["profileRevision"], hashlib.sha256(expected).hexdigest())
        self.assertEqual((Path(result["backup"]) / self.gpu.name).read_bytes(), doc.original)
        self.assertEqual(self.gpu.read_bytes(), expected)
        self.assertEqual(applied, [("reload", expected), (1, expected)])
        status, state = self.request("/api/state")
        self.assertEqual(status, 200)
        saved = state["profiles"][0]
        self.assertEqual(saved["CoreClkBoost"], core)
        self.assertEqual(saved["vfCurve"], decode_vf_curve(raw.hex()))
        self.assertEqual(self.request("/api/profile/save", data)[0], 409)
        self.assertEqual(len(applied), 2)

    def test_save_and_apply_while_stopped(self):
        self.running = False
        data = dict(self.profile_payload(), fields={"CoreClkBoost": 123456}, applyAfterSave=True)
        with patch.object(self.server, "apply") as apply:
            self.assertEqual(self.request("/api/profile/save", data)[0], 200)
            apply.assert_called_once_with(1)
        self.reload_ab.assert_not_called()

    def test_profile_save_rejections(self):
        data = self.profile_payload()
        original = self.gpu.read_bytes()
        self.admin = False
        status, error = self.request("/api/profile/save", data)
        self.assertEqual(status, 403)
        self.assertIn("管理员", error["error"])
        self.admin = True
        self.assertEqual(self.request("/api/profile/save", data, {"Origin": "https://invalid.test"})[0], 403)
        for key, value in (("CoreClkBoost", -1500001), ("CoreClkBoost", 500001), ("MemClkBoost", 3000001), ("PowerLimit", 49),
                           ("FanMode", True), ("FanMode", 2), ("FanSpeed", 101), ("Format", 2)):
            with self.subTest(key=key, value=value):
                self.assertEqual(self.request("/api/profile/save", dict(data, fields={key: value}))[0], 400)
        for change in (dict(number=True), dict(number=6), dict(offsets=[]), dict(applyAfterSave=1)):
            self.assertEqual(self.request("/api/profile/save", dict(data, **change))[0], 400)
        self.assertEqual(self.gpu.read_bytes(), original)
        self.assertFalse(self.config.backups.exists())

    def test_offset_boundaries_and_legacy_reduction(self):
        original = Ini(self.gpu).get("Profile1", "VFCurve")
        offsets = [p["offset"] for p in decode_vf_curve(original)["points"]]
        offsets[0] = 500.25
        data = dict(self.profile_payload(), offsets=offsets)
        before = self.gpu.read_bytes()
        self.assertEqual(self.request("/api/profile/save", data)[0], 400)
        self.assertEqual(self.gpu.read_bytes(), before)
        offsets[:2] = [500, -1139]
        self.assertEqual(self.request("/api/profile/save", data)[0], 200)
        encoded = Ini(self.gpu).get("Profile1", "VFCurve")
        self.assertEqual([p["offset"] for p in decode_vf_curve(encoded)["points"]], offsets)
        self.assertEqual(encode_vf_curve(encoded, offsets), encoded)

        legacy = struct.pack("<3I3f", 0x20000, 1, 0, 925, 2600, 700).hex()
        self.assertEqual(encode_vf_curve(legacy, [700]), legacy)
        self.assertEqual(decode_vf_curve(encode_vf_curve(legacy, [650]))["points"][0]["offset"], 650)
        with self.assertRaises(ValueError):
            encode_vf_curve(legacy, [701])

    def test_copy_defaults_to_profile(self):
        doc = Ini(self.gpu)
        factory = doc.get("Defaults", "VFCurve")
        offsets = [0] * decode_vf_curve(factory)["count"]
        fields = {k: int(doc.get("Defaults", k)) for k in ("CoreClkBoost", "MemClkBoost", "PowerLimit", "FanMode", "FanSpeed")}
        data = dict(self.profile_payload(), number=2, curveSource="defaults", offsets=offsets, fields=fields)
        status, result = self.request("/api/profile/save", data)
        self.assertEqual(status, 200, result)
        saved = Ini(self.gpu)
        self.assertEqual(saved.get("Defaults", "VFCurve"), factory)
        self.assertEqual(saved.get("Profile2", "VFCurve"), encode_vf_curve(factory, offsets))
        self.assertEqual((Path(result["backup"]) / self.gpu.name).read_bytes(), doc.original)
        for key, value in fields.items():
            self.assertEqual(saved.get("Profile2", key), str(value))

    def test_profile_without_curve(self):
        self.gpu.write_bytes(b"[Defaults]\r\n[Profile1]\r\nFanMode=1\r\n")
        state = self.config.profiles()
        self.assertIsNone(state["defaultsCurve"])
        self.assertIsNone(state["profiles"][0]["vfCurve"])
        self.assertFalse(state["profiles"][1]["available"])
        data = dict(self.profile_payload(), fields={"FanMode": 0, "FanSpeed": 50})
        with patch.object(self.server, "apply") as apply:
            self.assertEqual(self.request("/api/profile/save", data)[0], 200)
            apply.assert_not_called()
        self.assertEqual(Ini(self.gpu).get("Profile1", "FanSpeed"), "50")

    def test_profile_command(self):
        with patch("server.subprocess.Popen") as start:
            self.assertEqual(self.request("/api/profile/apply", {"number": 2})[0], 200)
            start.assert_called_once_with([str(EXES["afterburner"]), "-Profile2"], cwd=EXES["afterburner"].parent)

    def test_second_replace_failure_restores_first(self):
        data = self.payload()
        originals = [p.read_bytes() for p in (self.ab, self.rt)]
        data.update(rtss={"Limit": 72}, sources={"Framerate": {"Group": "测试"}})
        replace = Path.replace
        def fail_second(path, target):
            if target == self.rt:
                raise PermissionError("injected failure")
            return replace(path, target)
        with patch.object(Path, "replace", fail_second), self.assertRaises(PermissionError):
            self.config.save(data)
        self.assertEqual(originals, [p.read_bytes() for p in (self.ab, self.rt)])
        self.assertFalse(list(self.root.glob("*.tmp")))
