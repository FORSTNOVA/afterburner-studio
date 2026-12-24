from binascii import crc32
from pathlib import Path
import struct
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from steam_games import discover_steam, installed_launches, launch_info, read_appinfo, render_names, shard_index


def binary_vdf(tree, keys):
    blob = bytearray()
    for key, value in tree.items():
        name = key.encode()
        if name not in keys:
            keys.append(name)
        obj = isinstance(value, dict)
        blob.extend(struct.pack("<BI", 0 if obj else 1, keys.index(name)))
        blob.extend(binary_vdf(value, keys) if obj else value.encode() + b"\0")
    return blob + b"\x08"


def shard(number, records, *, header_fields=None, entry_fields=None):
    keys = []
    index, payload = bytearray(), bytearray()
    for app_id, kind, executable, summary_len in records:
        blob = binary_vdf({"appinfo": {"common": {"type": kind}, "config": {"launch": {
            "0": {"executable": executable, "config": {"oslist": "windows"}}}}}}, keys)
        data = bytes(20) + blob
        entry = dict(app_id=app_id, start=len(payload), size=len(data), summary=summary_len)
        if entry_fields:
            entry.update(entry_fields)
        index.extend(struct.pack("<4I", *entry.values()) + bytes(summary_len))
        payload.extend(data)
    strings = b"".join(key + b"\0" for key in keys)
    header = dict(magic=0x0756442A, universe=1, number=number, total=256, count=len(records),
                  index_bytes=len(index), key_count=len(keys), key_bytes=len(strings),
                  data_bytes=len(payload), index_crc=crc32(index + strings))
    if header_fields:
        header.update(header_fields)
    prefix = struct.pack("<10I", *header.values())
    return prefix + struct.pack("<I", crc32(prefix)) + index + strings + payload


class SteamDiscoveryTests(unittest.TestCase):
    def test_launch_metadata_filters_platform_and_configuration(self):
        keys = []
        blob = binary_vdf({"appinfo": {"common": {"type": "Game"}, "config": {"launch": {
            "0": {"executable": "Play.exe", "config": {"oslist": "windows"}},
            "1": {"executable": "mac.app", "config": {"oslist": "macos"}},
            "2": {"executable": "Setup.exe", "type": "config"},
        }}}}, keys)
        self.assertEqual(launch_info(blob, keys), (b"game", [Path("Play.exe")]))
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            cache = root / "appcache"
            cache.mkdir()
            steamapps = root / "steamapps"
            steamapps.mkdir()
            library = root / "another library"
            apps = library / "steamapps"
            folder = apps / "common" / "测试"
            folder.mkdir(parents=True)
            (folder / "Play.exe").touch()
            (apps / "appmanifest_42.acf").write_text('"installdir" "测试"', encoding="utf-8")
            path = str(library).replace("\\", "\\\\")
            (steamapps / "libraryfolders.vdf").write_text(f'"path" "{path}"', encoding="utf-8")
            record = struct.pack("<II", 42, 60 + len(blob)) + bytes(60) + blob + bytes(4)
            table = struct.pack("<I", len(keys)) + b"\0".join(keys) + b"\0"
            (cache / "appinfo.vdf").write_bytes(struct.pack("<IIQ", 0x07564429, 1, 16 + len(record)) + record + table)
            self.assertEqual(discover_steam(root), ("Play.exe",))

    def test_3dmark_tracks_workload_instead_of_launcher_or_helper(self):
        with TemporaryDirectory() as tmp:
            folder = Path(tmp)
            for rel in ("bin/x64/3DMark.exe", "dlc/foo/windows/bin/x64/3DMarkExample.exe",
                        "dlc/foo/windows/bin/x64/info.exe"):
                file = folder / rel
                file.parent.mkdir(parents=True, exist_ok=True)
                file.touch()
            self.assertEqual(render_names(223850, folder, b"application", [Path("bin/x64/3DMark.exe")]),
                             ["3DMarkExample.exe"])
            self.assertEqual(render_names(431960, folder, b"application", [Path("bin/x64/3DMark.exe")]), [])


class SteamShardTests(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.cache = self.root / "appcache"
        self.directory = self.cache / "appinfo"
        self.directory.mkdir(parents=True)
        self.file = self.directory / "appinfo_6a.vdf"
        self.records = [(477160, "Game", "Human.exe", 64)]

    def test_shards_from_installed_steam_client(self):
        for app_id, number in ((223850, 0x8e), (477160, 0x6a), (993090, 0x6a),
                               (236390, 0xb5), (1449850, 0xb5), (3241660, 0xff)):
            self.assertEqual(shard_index(app_id), number)

    def test_multiple_libraries_shared_shard_and_3dmark_dlc(self):
        libraries = [self.root, self.root / "库 2"]
        for lib in libraries:
            (lib / "steamapps").mkdir(parents=True)
        (self.root / "steamapps/libraryfolders.vdf").write_text(
            "".join(f'"path" "{lib}"\n' for lib in libraries), encoding="utf-8")

        def install(lib, app_id, name, exes):
            base = lib / "steamapps"
            (base / f"appmanifest_{app_id}.acf").write_text(f'"installdir" "{name}"', encoding="utf-8")
            for relative in exes:
                file = base / "common" / name / relative
                file.parent.mkdir(parents=True, exist_ok=True)
                file.touch()

        install(libraries[0], 477160, "Human Fall Flat", ["Human.exe"])
        install(libraries[1], 993090, "Lossless Scaling", ["LosslessScaling.exe"])
        install(libraries[1], 223850, "3DMark", ["bin/x64/3DMark.exe", "bin/x64/SystemInfoHelper.exe",
                                               "dlc/test/bin/x64/3DMarkTimeSpy.exe",
                                               "dlc/test/bin/arm64/3DMarkTimeSpy.exe"])
        self.file.write_bytes(shard(0x6a, [(47, "Game", "NotInstalled.exe", 72),
                                          *self.records, (993090, "Application", "LosslessScaling.exe", 64)]))
        (self.directory / "appinfo_8e.vdf").write_bytes(
            shard(0x8e, [(223850, "Application", "bin/x64/3DMark.exe", 68)]))
        # Unrelated shards do not take part in a scan.
        (self.directory / "appinfo_ff.vdf").write_bytes(b"unused")
        with patch("steam_games.read_appinfo", wraps=read_appinfo) as read:
            self.assertEqual(discover_steam(self.root), ("3DMarkTimeSpy.exe", "Human.exe"))
            self.assertCountEqual([c.args[0].name for c in read.call_args_list],
                                  ["appinfo_6a.vdf", "appinfo_8e.vdf"])

    def test_missing_required_shard_does_not_silently_switch_cache(self):
        (self.cache / "appinfo.vdf").write_bytes(b"stale")
        with self.assertRaisesRegex(FileNotFoundError, "appinfo_6a.vdf"):
            installed_launches(self.cache, {477160})

    def test_bad_headers_and_index_fields_name_bad_shard(self):
        for fields, message in (({"magic": 1}, "版本"), ({"number": 2}, "编号"), ({"total": 64}, "编号"),
                                ({"data_bytes": 8192}, "长度"), ({"index_crc": 0}, "校验"),
                                ({"count": 2}, "索引"), ({"count": 0}, "索引"), ({"key_count": 42}, "键表")):
            with self.subTest(fields=fields):
                self.file.write_bytes(shard(0x6a, self.records, header_fields=fields))
                with self.assertRaisesRegex(ValueError, f"appinfo_6a.vdf.*{message}"):
                    installed_launches(self.cache, {477160})

    def test_truncated_or_corrupt_file_is_not_a_partial_result(self):
        valid = bytearray(shard(0x6a, self.records))
        for pos in (40, 60):
            broken = valid.copy()
            broken[pos] ^= 1
            self.file.write_bytes(broken)
            with self.assertRaisesRegex(ValueError, "校验"):
                installed_launches(self.cache, {477160})
        for length in (24, len(valid) - 1):
            self.file.write_bytes(valid[:length])
            with self.assertRaisesRegex(ValueError, "appinfo_6a.vdf"):
                installed_launches(self.cache, {477160})

    def test_invalid_record_offsets_are_rejected(self):
        for fields in ({"size": 20}, {"start": 10000}, {"summary": 10000}):
            with self.subTest(fields=fields):
                self.file.write_bytes(shard(0x6a, self.records, entry_fields=fields))
                with self.assertRaisesRegex(ValueError, "应用 477160"):
                    installed_launches(self.cache, {477160})

    def test_missing_and_duplicate_installed_ids(self):
        self.file.write_bytes(shard(0x6a, self.records))
        with self.assertRaisesRegex(ValueError, "缺少.*993090"):
            installed_launches(self.cache, {477160, 993090})
        self.file.write_bytes(shard(0x6a, self.records * 2))
        with self.assertRaisesRegex(ValueError, "重复.*477160"):
            installed_launches(self.cache, {477160})
