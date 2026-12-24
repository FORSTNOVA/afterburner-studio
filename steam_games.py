"""Discover installed Windows render executables from Steam's local metadata."""
from binascii import crc32
import mmap
from pathlib import Path
import re
import struct
import winreg

from monitor_targets import unique_names


# Steam's appinfo v42 layout: https://github.com/xPaw/SteamAppInfo#shard-files-version-42
SHARD_HEADER = struct.Struct("<11I")
INDEX_ENTRY = struct.Struct("<4I")
BINARY_DIGEST_SIZE = 20


def steam_root():
    # A machine-wide install can exist before this user first signs in to Steam.
    for hive, key, value, view in (
        (winreg.HKEY_CURRENT_USER, r"Software\Valve\Steam", "SteamPath", 0),
        (winreg.HKEY_LOCAL_MACHINE, r"Software\Valve\Steam", "InstallPath", winreg.KEY_WOW64_32KEY),
    ):
        try:
            with winreg.OpenKey(hive, key, 0, winreg.KEY_READ | view) as handle:
                path, _ = winreg.QueryValueEx(handle, value)
        except FileNotFoundError:
            continue
        return Path(path)
    return None


def text_fields(file, name):
    text = file.read_text(encoding="utf-8-sig")
    return [v.replace(r"\\", "\\") for v in
            re.findall(rf'^\s*"{name}"\s+"([^"\r\n]+)"\s*$', text, re.MULTILINE | re.IGNORECASE)]


def binary_fields(blob, keys):
    """Yield string fields with their full KeyValues path within one app record."""
    path = []
    offset = 0
    while offset < len(blob):
        kind = blob[offset]
        offset += 1
        if kind == 8:
            if not path:
                if offset != len(blob):
                    raise ValueError("Steam 应用记录结尾异常")
                return
            path.pop()
            continue
        index, = struct.unpack_from("<I", blob, offset)
        name = keys[index]
        offset += 4
        if kind == 0:
            path.append(name)
        elif kind == 1:
            end = blob.index(0, offset)
            yield (*path, name), blob[offset:end]
            offset = end + 1
        elif kind in (2, 3, 4, 6, 7, 10):
            offset += 8 if kind in (7, 10) else 4
        else:
            raise ValueError(f"Steam 应用记录包含未知字段类型 {kind}")
    raise ValueError("Steam 应用记录缺少结束符")


def launch_info(blob, keys):
    app_type = None
    entries = {}
    for path, value in binary_fields(blob, keys):
        if path == (b"appinfo", b"common", b"type"):
            app_type = value.lower()
        if len(path) >= 5 and path[:3] == (b"appinfo", b"config", b"launch"):
            if path[4:] in ((b"executable",), (b"type",), (b"config", b"oslist")):
                entries.setdefault(path[3], {})[path[-1]] = value
    paths = []
    for entry in entries.values():
        if b"oslist" in entry and b"windows" not in entry[b"oslist"].lower().split(b","):
            continue
        if entry.get(b"type") in (b"config", b"server", b"editor", b"benchmark"):
            continue
        if b"executable" in entry:
            paths.append(Path(entry[b"executable"].decode("utf-8")))
    return app_type, paths


def installed_apps(root):
    library_file = root / "steamapps/libraryfolders.vdf"
    libraries = text_fields(library_file, "path")
    if not libraries:
        raise ValueError(f"Steam 库列表缺少路径：{library_file}")
    apps = {}
    for library in libraries:
        steamapps = Path(library) / "steamapps"
        if not steamapps.is_dir():  # A removable library can be offline.
            continue
        for manifest in steamapps.glob("appmanifest_*.acf"):
            folders = text_fields(manifest, "installdir")
            if len(folders) != 1 or Path(folders[0]).name != folders[0] or folders[0] == "..":
                raise ValueError(f"Steam 游戏安装目录无效：{manifest}")
            folder = steamapps / "common" / folders[0]
            if folder.is_dir():
                apps[int(manifest.stem.removeprefix("appmanifest_"))] = folder
    return apps


def render_names(app_id, folder, app_type, launches):
    if app_id == 223850:  # 3DMark runs its benchmarks in separate DLC processes.
        return [p.name for p in (folder / "dlc").rglob("3DMark*.exe") if p.parent.name.lower() in {"x64", "arm64", "x86"}]
    if app_type != b"game":
        return []
    if app_id == 236390:  # War Thunder's Steam entry launches the updater.
        return [p.name for p in folder.glob("win*/aces.exe")]
    # Packaged Unreal games often expose only a bootstrapper to Steam.
    shipping = [p.name for p in folder.glob("*/Binaries/Win*/*-Shipping.exe")]
    return shipping + [p.name for p in launches if p.suffix.lower() == ".exe"
                       and not p.anchor and ".." not in p.parts and (folder / p).is_file()]


def shard_index(app_id):
    """Steam uses the low byte of the 32-bit MurmurHash3 finalizer."""
    h = ((app_id ^ (app_id >> 16)) * 0x85EBCA6B) & 0xffffffff
    h = ((h ^ (h >> 13)) * 0xC2B2AE35) & 0xffffffff
    return (h ^ (h >> 16)) & 0xff


def key_table(raw, count):
    keys = raw.split(b"\0")
    if len(keys) != count + 1 or keys[-1]:
        raise ValueError("Steam 应用缓存键表不完整")
    keys.pop()  # Final NUL terminator, not an extra key.
    return keys


def single_records(data, wanted):
    """v41 stores its shared key table after the application records."""
    magic, _, table = struct.unpack_from("<IIQ", data)
    if magic != 0x07564429:
        raise ValueError(f"未支持的 Steam 应用缓存版本 {magic:#x}")
    count, = struct.unpack_from("<I", data, table)
    keys = key_table(data[table + 4:], count)
    offset = 16
    while True:
        app_id, = struct.unpack_from("<I", data, offset)
        if not app_id:
            break
        size, = struct.unpack_from("<I", data, offset + 4)
        end = offset + 8 + size
        if size < 60 or end > table:
            raise ValueError(f"应用 {app_id} 的缓存长度异常")
        if app_id in wanted:
            yield app_id, data[offset + 68:end], keys
        offset = end


def shard_records(data, index, wanted):
    """v42 has a variable-length index and a separate key table in every shard."""
    (magic, _, number, total, count, index_bytes, key_count, key_bytes,
     data_bytes, index_crc, header_crc) = SHARD_HEADER.unpack_from(data)
    if magic != 0x0756442A:
        raise ValueError(f"未支持的 Steam 分片版本 {magic:#x}")
    if number != index or total != 256:
        raise ValueError(f"Steam 分片编号异常，预期 {index}/256，实际 {number}/{total}")
    offset = SHARD_HEADER.size
    index_end = offset + index_bytes
    payload = index_end + key_bytes
    if payload + data_bytes != len(data):
        raise ValueError("Steam 分片长度与文件头不一致")
    if crc32(data[:offset - 4]) != header_crc or crc32(data[offset:payload]) != index_crc:
        raise ValueError("Steam 分片头或索引校验失败")
    keys = key_table(data[index_end:payload], key_count)
    for _ in range(count):
        if offset + INDEX_ENTRY.size > index_end:
            raise ValueError("Steam 分片索引不完整")
        app_id, start, size, summary_size = INDEX_ENTRY.unpack_from(data, offset)
        offset += INDEX_ENTRY.size + summary_size
        if offset > index_end or start + size > data_bytes:
            raise ValueError(f"应用 {app_id} 的分片记录越界")
        if app_id in wanted:
            if size <= BINARY_DIGEST_SIZE:
                raise ValueError(f"应用 {app_id} 缺少二进制记录")
            pos = payload + start
            yield app_id, data[pos + BINARY_DIGEST_SIZE:pos + size], keys
    if offset != index_end:
        raise ValueError("Steam 分片索引长度与条目数不一致")


def read_appinfo(file, wanted, index=None):
    records = {}
    try:
        with file.open("rb") as stream, mmap.mmap(stream.fileno(), 0, access=mmap.ACCESS_READ) as data:
            entries = single_records(data, wanted) if index is None else shard_records(data, index, wanted)
            for app_id, blob, keys in entries:
                if app_id in records:
                    raise ValueError(f"重复的 Steam 应用记录 {app_id}")
                records[app_id] = launch_info(blob, keys)
            missing = wanted - records.keys()
            if missing:
                raise ValueError(f"缺少已安装应用的记录 {sorted(missing)}")
    except (ValueError, IndexError, struct.error) as exc:
        raise ValueError(f"无法识别 {file}：{exc}") from exc
    return records


def installed_launches(cache, app_ids):
    shards = cache / "appinfo"
    single = cache / "appinfo.vdf"
    if shards.is_dir():
        # Only open shards for installed apps, once per shard, even for multiple libraries.
        buckets = {}
        for app_id in app_ids:
            buckets.setdefault(shard_index(app_id), set()).add(app_id)
        records = {}
        for index, wanted in buckets.items():
            file = shards / f"appinfo_{index:02x}.vdf"
            records.update(read_appinfo(file, wanted, index))
        return records
    if single.is_file():
        return read_appinfo(single, app_ids)
    raise FileNotFoundError(f"未找到 Steam 应用缓存：{shards} 或 {single}")


def discover_steam(root):
    apps = installed_apps(root)
    records = installed_launches(root / "appcache", apps.keys())
    names = []
    for app_id, (kind, launches) in records.items():
        names.extend(render_names(app_id, apps[app_id], kind, launches))
    return unique_names(sorted(names, key=str.casefold))
