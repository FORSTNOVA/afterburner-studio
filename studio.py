import ctypes
import hashlib
import json
import math
import os
import re
import shutil
import subprocess
import struct
import stat
import tempfile
import time
from datetime import datetime
from pathlib import Path, PureWindowsPath

from exe_name import validate_exe
from ini_store import Ini, ab_color, rtss_read, rtss_write

ROOT = Path(__file__).resolve().parent
AB = Path(r"C:\Program Files (x86)\MSI Afterburner")
RT = Path(r"C:\Program Files (x86)\RivaTuner Statistics Server")
AB_CFG = AB / "Profiles/MSIAfterburner.cfg"
RT_CFG = RT / "Profiles/Global"
EXES = {"afterburner": AB / "MSIAfterburner.exe", "rtss": RT / "RTSS.exe"}
COLORS = ("BaseColor", "BgndColor", "FillColor")
SWITCHES = set("EnableOSD EnableStat EnableBgnd EnableFill IntegerFramerate EnableFrametimeHistory ShowInOSD ShowOSDTime".split())
RT_KEYS = ("EnableOSD EnableStat EnableBgnd EnableFill BaseColor BgndColor FillColor PositionX PositionY "
           "ZoomRatio CoordinateSpace RefreshPeriod IntegerFramerate EnableFrametimeHistory "
           "FrametimeHistoryWidth FrametimeHistoryHeight FrametimeHistoryStyle Limit").split()
SOURCE_KEYS = ("ShowInOSD", "OSDItemType", "GraphColor", "Group")
SETTINGS = ("OSDLayout", "ShowOSDTime")
NAMES = {"temperature": "温度", "usage": "使用率", "clock": "频率", "power": "功耗",
         "core clock": "核心频率", "memory clock": "显存频率", "voltage": "电压",
         "memory usage": "显存占用", "fan speed": "风扇转速", "power percent": "功耗百分比",
         "fan tachometer": "风扇转速计", "bus usage": "总线使用率", "temp limit": "温度限制",
         "power limit": "功耗限制", "voltage limit": "电压限制"}
FRAMES = {"Framerate": "帧率 FPS", "Frametime": "帧时间", "Framerate Avg": "平均帧率",
          "Framerate Max": "最高帧率", "Framerate Min": "最低帧率", "RAM usage": "内存占用",
          "Commit charge": "已提交内存"}


def label(name):
    if name in FRAMES:
        return FRAMES[name], "系统"
    if name.startswith("Framerate "):
        return name.replace("Framerate", "帧率"), "系统"
    match = re.fullmatch(r"((?:GPU|CPU)\d*) (.+)", name)
    prefix, metric = match.groups() if match else ("GPU", name)
    if metric.lower() in NAMES:
        return prefix + " " + NAMES[metric.lower()], prefix[:3]
    return name, prefix[:3] if match or name.startswith("Fan ") else "系统"


def read_value(doc, section, key, order):
    value = doc.get(section, key)
    if value is None or key == "Group":
        return value
    if key in COLORS:
        return rtss_read(value)
    if key == "GraphColor":
        return ab_color(value, order)
    return int(value) if value else None


def read_hotkey(doc, key):
    raw = doc.get("Settings", key)
    if raw is None or not re.fullmatch(r"[0-9a-fA-F]{8}[hH]", raw):
        raise ValueError(f"[Settings] {key} 热键编码缺失或无效：{raw!r}")
    code = int(raw[:-1], 16)
    if code == 0:
        return "未设置"

    modifiers, vk = divmod(code, 1 << 16)
    if modifiers & ~0x0F or not 0 < vk < 0xFF:
        raise ValueError(f"[Settings] {key} 无法识别热键编码 {raw}")
    # HOTKEYF_EXT (0x08) marks an extended key and has no modifier label.
    parts = [name for bit, name in ((0x02, "Ctrl"), (0x04, "Alt"), (0x01, "Shift")) if modifiers & bit]
    if vk in (0x21, 0x22):
        name = "PageUp" if vk == 0x21 else "PageDown"
    else:
        user32 = ctypes.windll.user32
        scan = user32.MapVirtualKeyW(vk, 4)  # MAPVK_VK_TO_VSC_EX
        key_param = (scan & 0xFF) << 16
        if scan >> 8 == 0xE0:
            key_param |= 1 << 24
        buffer = ctypes.create_unicode_buffer(128)
        if not scan or not user32.GetKeyNameTextW(key_param, buffer, len(buffer)):
            raise ValueError(f"[Settings] {key} 无法识别虚拟键 0x{vk:02X}（{raw}）")
        name = buffer.value
    return " + ".join([*parts, name])


def validate_fields(data, allowed):
    if type(data) is not dict or set(data).difference(allowed):
        raise ValueError(f"字段无效，允许 {', '.join(allowed)}")


def encode(key, value, original, order):
    if key == "Group":
        if type(value) is not str or re.search(r"[\x00-\x1f\x7f]|[ \t][;#]", value) or value.strip() != value:
            raise ValueError("分组含不支持的空白、注释或控制字符")
        return value
    if key in COLORS:
        return rtss_write(value, original)
    if key == "GraphColor":
        if not isinstance(value, str) or not value.startswith("#"):
            raise ValueError("图表色须为 #RRGGBB")
        return ab_color(value, order)
    bounds = {"OSDItemType": (0, 2), "Limit": (0, 2147483647), "RefreshPeriod": (1, 2147483647),
              "ZoomRatio": (1, 2147483647)}
    low, high = (0, 1) if key in SWITCHES else bounds.get(key, (-2147483648, 2147483647))
    if type(value) is not int or not low <= value <= high:
        raise ValueError(f"{key} 须为 {low} 至 {high} 的整数")
    return str(value)


class Conflict(ValueError):
    pass


RECOMMENDED_EXES = {"smartvpn_windows.exe", "antigravity.exe", "gemini.exe", "chatgpt.exe",
                    "lm studio.exe", "cc-switch.exe", "gameviewer.exe"}


def check_profile_path(path):
    if path.lstat().st_file_attributes & stat.FILE_ATTRIBUTE_REPARSE_POINT:
        raise ValueError(f"配置路径不能是重解析点：{path}")


def hooking_field(doc):
    def spelling(names, expected):
        matches = [name for name in names if name.casefold() == expected.casefold()]
        if len(matches) > 1:
            raise ValueError(f"{doc.path} 含重复的 {expected}")
        return matches[0] if matches else expected

    section = spelling(doc.sections, "Hooking")
    if section not in doc.sections:
        return section, "EnableHooking", None
    key = spelling(doc.sections[section], "EnableHooking")
    return section, key, doc.get(section, key)


def excluded_profiles(directory):
    check_profile_path(directory)
    rows = []
    for path in sorted(directory.iterdir()):
        if path.name.lower().endswith(".exe.cfg"):
            check_profile_path(path)
            if hooking_field(Ini(path))[2] == "0":
                rows.append(dict(exe=path.stem, enableHooking=0, path=str(path)))
    return rows


PROFILE_LIMITS = {"CoreClkBoost": (-1500000, 500000), "MemClkBoost": (-2000000, 3000000),
                  "PowerLimit": (50, 120), "FanMode": (0, 1), "FanSpeed": (0, 100)}


def decode_vf_curve(hex_str):
    if (type(hex_str) is not str or len(hex_str) < 24 or len(hex_str) % 2
            or not re.fullmatch("[0-9a-fA-F]+", hex_str)):
        raise ValueError("VFCurve 十六进制数据无效")
    raw = bytes.fromhex(hex_str)
    version, count, flags = struct.unpack_from("<3I", raw)
    if version != 0x20000 or count == 0 or 12 + count * 12 > len(raw):
        raise ValueError("VFCurve 版本、点数或数据长度无效")
    points = []
    for i, (voltage, base, offset) in enumerate(struct.iter_unpack("<3f", raw[12:12 + count * 12])):
        if not all(map(math.isfinite, (voltage, base, offset))):
            raise ValueError(f"VFCurve 节点 {i} 含非有限值")
        points.append(dict(index=i, voltage=voltage, base=base, offset=offset, target=base + offset))
    return dict(version=version, count=count, flags=flags, points=points)


def encode_vf_curve(original_hex, offsets):
    curve = decode_vf_curve(original_hex)
    if type(offsets) is not list or len(offsets) != curve["count"]:
        raise ValueError("VFCurve 偏移数量与节点数不符")
    raw = bytearray.fromhex(original_hex)
    for point, offset in zip(curve["points"], offsets):
        if type(offset) not in (int, float) or not -1500 <= offset <= max(500, point["offset"]):
            raise ValueError(f"节点 {point['index']} 的偏移超出 -1500 至 +500 MHz 安全边界，已有超上限偏移只允许保持或减小")
        if offset != point["offset"]:
            struct.pack_into("<f", raw, 20 + point["index"] * 12, offset)
    encoded = raw.hex().upper()
    return original_hex if encoded == original_hex.upper() else encoded


class Config:
    def __init__(self, ab=AB_CFG, rt=RT_CFG, backups=ROOT / "backups", color_order="bgr"):
        self.ab, self.rt, self.backups, self.color_order = ab, rt, backups, color_order

    def exclusions(self):
        return excluded_profiles(self.rt.parent)

    def template_exclusions(self):
        directory = self.rt.parent.parent / "ProfileTemplates"
        if not directory.exists():
            return set()
        return {row["exe"].casefold() for row in excluded_profiles(directory)}

    def change_exclusions(self, payload):
        if type(payload) is not dict or payload.get("action") not in ("add", "remove"):
            raise ValueError("排除名单操作须为 add 或 remove")
        adding = payload["action"] == "add"
        if (set(payload) != {"action", "exes" if adding else "exe", "restartRtss"}
                or type(payload["restartRtss"]) is not bool):
            raise ValueError("排除名单字段或重启选项无效")
        names = payload["exes"] if adding else [payload["exe"]]
        if type(names) is not list or not names:
            raise ValueError("请提供非空的进程名列表")
        for name in names:
            validate_exe(name)

        directory = self.rt.parent
        check_profile_path(directory)
        # Prepare the whole batch before creating any backups or changing live files.
        changes = {}
        for path in dict.fromkeys(directory / (name + ".cfg") for name in names):
            if not os.path.lexists(path):
                if not adding:
                    raise ValueError(f"未找到用户排除配置：{path.name}")
                changes[path] = (None, b"[Hooking]\r\nEnableHooking=0\r\n")
                continue
            check_profile_path(path)
            doc = Ini(path)
            section, key, value = hooking_field(doc)
            if adding:
                if value != "0":
                    if section not in doc.sections:
                        doc.append_section(section)
                    doc.set(section, key, "0")
                    changes[path] = (doc.original, doc.bytes())
            elif value == "0":
                changes[path] = (doc.original, None)
            else:
                raise ValueError(f"{path.name} 未屏蔽 OSD，不能移除")

        if not changes:
            return None
        return self._commit_exclusions(changes)

    def _commit_exclusions(self, changes):
        originals = {path: before for path, (before, _) in changes.items() if before is not None}
        backup = None
        if originals:
            backup = self.backups / datetime.now().strftime("%Y%m%d_%H%M%S_%f")
            backup.mkdir(parents=True)
            for path, original in originals.items():
                (backup / path.name).write_bytes(original)

        with tempfile.TemporaryDirectory(dir=self.rt.parent) as temp:
            staging = Path(temp)
            for path, (_, data) in changes.items():
                if data is not None:
                    (staging / path.name).write_bytes(data)
            committed = []
            try:
                for path, (original, data) in changes.items():
                    staged = staging / path.name
                    if original is None:
                        staged.rename(path)  # Windows rename rejects an existing destination.
                    else:
                        check_profile_path(path)
                        if path.read_bytes() != original:
                            raise Conflict(f"{path.name} 在保存期间已变化，请刷新")
                        if data is None:
                            path.unlink()
                        else:
                            staged.replace(path)
                    committed.append(path)
            except (OSError, ValueError):
                # Only additions and updates can be followed by another item in a batch.
                for path in reversed(committed):
                    original, data = changes[path]
                    if path.read_bytes() != data:
                        raise Conflict(f"{path.name} 在回滚期间已变化，请检查排除名单")
                    if original is None:
                        path.unlink()
                    else:
                        staged = staging / path.name
                        staged.write_bytes(original)
                        staged.replace(path)
                raise
        return backup

    def load(self):
        ab, rt = Ini(self.ab), Ini(self.rt)
        raw = ab.get("Settings", "Sources")
        if raw is None:
            raise ValueError("缺少 [Settings] Sources 排序表")
        tokens = raw.split(",")
        if any(not re.fullmatch(r"[+-].+", token) for token in tokens):
            raise ValueError("Sources 排序表的启停标记无效")
        flags = {token[1:]: token[0] for token in tokens}
        if len(flags) != len(tokens):
            raise ValueError("Sources 排序表含重复名称")
        names = [s[7:] for s in ab.sections if s.startswith("Source ")]
        ordered = [name for name in flags if name in names]
        sources = []
        for name in ordered + [n for n in names if n not in flags]:
            title, category = label(name)
            row = {k: read_value(ab, "Source " + name, k, self.color_order) for k in SOURCE_KEYS}
            sources.append(dict(row, name=name, label=title, category=category, ordered=name in flags,
                                active=flags[name] == "+" if name in flags else None))
        state = dict(revision=hashlib.sha256(ab.original + b"\0" + rt.original).hexdigest(),
                     sources=sources, settings={k: read_value(ab, "Settings", k, self.color_order) for k in SETTINGS},
                     rtss={k: read_value(rt, "Framerate" if k == "Limit" else "OSD", k, self.color_order)
                           for k in RT_KEYS})
        for key in ("BeginRecordHotkey", "EndRecordHotkey"):
            state["settings"][key] = read_hotkey(ab, key)
        fill = rt.get("OSD", "FillColor")
        state["fillAlpha"] = int(fill[:2], 16) / 255 if fill is not None else None
        return ab, rt, tokens, state

    def profile_document(self):
        paths = list(self.ab.parent.glob("VEN_10DE*.cfg"))
        if len(paths) != 1:
            raise ValueError(f"预期一份 NVIDIA Profile 文件，实际找到 {len(paths)} 份")
        return Ini(paths[0])

    def profiles(self):
        doc = self.profile_document()
        def read_section(section):
            if section not in doc.sections:
                return dict.fromkeys((*PROFILE_LIMITS, "vfCurve"))
            curve = doc.get(section, "VFCurve")
            fields = {k: read_value(doc, section, k, self.color_order) for k in PROFILE_LIMITS}
            return dict(fields, vfCurve=decode_vf_curve(curve) if curve else None)

        rows = []
        for number in range(1, 6):
            section = f"Profile{number}"
            row = read_section(section)
            rows.append(dict(row, number=number, available=section in doc.sections, VFCurve=row["vfCurve"] is not None))
        defaults = read_section("Defaults")
        return dict(profiles=rows, profileRevision=hashlib.sha256(doc.original).hexdigest(),
                    defaults=defaults, defaultsCurve=defaults["vfCurve"])

    def save_profile(self, payload):
        required = {"profileRevision", "number", "fields", "offsets", "applyAfterSave"}
        if type(payload) is not dict or set(payload) not in (required, required | {"curveSource"}):
            raise ValueError("Profile 保存请求字段不完整或含未知字段")
        source = payload.get("curveSource", "profile")
        if source not in ("profile", "defaults") or (source == "defaults" and payload["offsets"] is None):
            raise ValueError("曲线来源或偏移无效")
        number = payload["number"]
        if type(number) is not int or number not in range(1, 6):
            raise ValueError("Profile 编号须为 1 至 5")
        if type(payload["applyAfterSave"]) is not bool or type(payload["profileRevision"]) is not str:
            raise ValueError("Profile 版本或应用选项类型无效")
        doc = self.profile_document()
        if hashlib.sha256(doc.original).hexdigest() != payload["profileRevision"]:
            raise Conflict("显卡配置已变化，请刷新后重新编辑")
        section = f"Profile{number}"
        if section not in doc.sections:
            raise ValueError(f"{section} 未配置")
        fields = payload["fields"]
        validate_fields(fields, PROFILE_LIMITS)
        for key, value in fields.items():
            low, high = PROFILE_LIMITS[key]
            if type(value) is not int or not low <= value <= high:
                raise ValueError(f"{key} 须为 {low} 至 {high} 的整数")
            if read_value(doc, section, key, self.color_order) != value:
                doc.set(section, key, str(value))
        if payload["offsets"] is not None:
            original = doc.get(section, "VFCurve")
            template = doc.get("Defaults", "VFCurve") if source == "defaults" else original
            encoded = encode_vf_curve(template, payload["offsets"])
            if encoded != original:
                doc.set(section, "VFCurve", encoded)
        data = doc.bytes()
        backup = self.backups / datetime.now().strftime("%Y%m%d_%H%M%S_%f")
        backup.mkdir(parents=True)
        (backup / doc.path.name).write_bytes(doc.original)
        with tempfile.NamedTemporaryFile(dir=doc.path.parent, delete=False, suffix=".tmp") as staged:
            temp = Path(staged.name)
        try:
            temp.write_bytes(data)
            if doc.path.read_bytes() != doc.original:
                raise Conflict("保存期间显卡配置发生变化，请刷新后重新编辑")
            temp.replace(doc.path)
        finally:
            temp.unlink(missing_ok=True)
        return backup

    def save(self, payload):
        required = {"revision", "settings", "rtss", "sources", "order", "restart"}
        if type(payload) is not dict or set(payload) != required:
            raise ValueError("保存请求字段不完整或含未知字段")
        ab, rt, tokens, state = self.load()
        if payload["revision"] != state["revision"]:
            raise Conflict("配置已变化，请重新加载后编辑")
        restart = payload["restart"]
        if type(restart) is not list or any(type(n) is not str or n not in EXES for n in restart) or len(set(restart)) != len(restart):
            raise ValueError("重启目标无效")
        def modify(doc, section, changes):
            for key, value in changes.items():
                doc.set(section, key, encode(key, value, doc.get(section, key), self.color_order))

        validate_fields(payload["settings"], SETTINGS)
        modify(ab, "Settings", payload["settings"])
        validate_fields(payload["rtss"], RT_KEYS)
        for k, v in payload["rtss"].items():
            modify(rt, "Framerate" if k == "Limit" else "OSD", {k: v})
        validate_fields(payload["sources"], [s["name"] for s in state["sources"]])
        flags = {s["name"]: "+" if s["active"] else "-" for s in state["sources"] if s["ordered"]}
        for name, changes in payload["sources"].items():
            validate_fields(changes, (*SOURCE_KEYS, "active") if name in flags else SOURCE_KEYS)
            fields = changes.copy()
            if "active" in fields:
                active = fields.pop("active")
                if type(active) is not bool:
                    raise ValueError(f"{name} 的 active 须为布尔值")
                flags[name] = "+" if active else "-"
            elif name in flags and fields.get("ShowInOSD") == 1:
                flags[name] = "+"
            modify(ab, "Source " + name, fields)
        order = payload["order"]
        if order is None:
            order = flags.keys()
        elif type(order) is not list or any(type(n) is not str for n in order) or len(order) != len(flags) or set(order) != flags.keys():
            raise ValueError("排序必须完整包含所有可排序的监控源")
        replacement = (flags[n] + n for n in order)
        updated = [next(replacement) if t[1:] in flags else t for t in tokens]
        if updated != tokens:
            ab.set("Settings", "Sources", ",".join(updated))

        changed = {}
        for doc in (ab, rt):
            data = doc.bytes()
            if data != doc.original:
                changed[doc] = data
        stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        backup = self.backups / stamp
        try:
            backup.mkdir(parents=True, exist_ok=False)
        except FileExistsError as exc:
            raise Conflict("本秒已有备份，请稍后再次保存") from exc
        for doc in (ab, rt):
            (backup / doc.path.name).write_bytes(doc.original)
        staged, written = {}, []
        try:
            for doc, data in changed.items():
                tmp = doc.path.with_name(doc.path.name + ".studio.tmp")
                with tmp.open("xb") as out:
                    staged[doc] = tmp
                    out.write(data)
            for doc, tmp in staged.items():
                if doc.path.read_bytes() != doc.original:
                    raise Conflict("保存期间配置发生变化，请重新加载")
                tmp.replace(doc.path)
                written.append(doc)
        except (OSError, Conflict) as failure:
            for doc in reversed(written):
                if doc.path.read_bytes() != changed[doc]:
                    raise Conflict(f"回滚遇到外部修改，请检查备份 {backup}") from failure
                shutil.copyfile(backup / doc.path.name, staged[doc])
                staged[doc].replace(doc.path)
            raise
        finally:
            for tmp in staged.values():
                tmp.unlink(missing_ok=True)
        return backup


def run(args, timeout=10, encoding="mbcs"):
    return subprocess.run(args, check=True, capture_output=True, text=True, encoding=encoding,
                          timeout=timeout, creationflags=subprocess.CREATE_NO_WINDOW).stdout


def running_gui_candidates(template_exclusions):
    command = """
    $ErrorActionPreference = 'Stop'
    [Console]::OutputEncoding = [System.Text.UTF8Encoding]::new($false)
    $rows = @(Get-Process | Where-Object { $_.MainWindowHandle -ne 0 } |
        Select-Object @{n='exe';e={$_.ProcessName + '.exe'}}, @{n='title';e={$_.MainWindowTitle}}, Path)
    ConvertTo-Json -InputObject $rows -Compress
    """
    rows = json.loads(run(["powershell.exe", "-NoProfile", "-NonInteractive", "-Command", command],
                          encoding="utf-8-sig"))
    windows = PureWindowsPath(os.environ["SystemRoot"])
    candidates = {}
    for row in rows:
        exe, path = row["exe"], row["Path"]
        name = exe.casefold()
        if name in template_exclusions or (path and PureWindowsPath(path).is_relative_to(windows)):
            continue
        if not path:
            raise RuntimeError(f"无法读取窗口进程 {exe} 的路径，请刷新或以管理员身份重新识别")
        if name not in candidates:
            candidates[name] = dict(exe=exe, path=path, title=row["title"], recommended=name in RECOMMENDED_EXES)
    return sorted(candidates.values(), key=lambda row: (not row["recommended"], row["exe"].casefold()))


def processes():
    output = run(["tasklist.exe", "/fo", "csv", "/nh"])
    names = {line.split('","', 1)[0].lstrip('"').lower() for line in output.splitlines()}
    return {k: path.name.lower() in names for k, path in EXES.items()}


def restart_apps(names):
    for n in names:
        path = EXES[n]
        path.resolve(strict=True)
        # Stop only the configured installation. Wait for its handles to close
        # before starting the replacement process.
        command = (f"$ErrorActionPreference='Stop'; "
                   f"Get-Process | Where-Object {{ $_.ProcessName -eq '{path.stem}' "
                   f"-and $_.Path -eq '{path}' }} | ForEach-Object {{ "
                   "$_.Kill(); if (!$_.WaitForExit(5000)) { throw 'Process exit timed out' } }")
        run(["powershell.exe", "-NoProfile", "-NonInteractive", "-Command", command])
        subprocess.Popen([str(path)], cwd=path.parent)


def reload_afterburner():
    restart_apps(["afterburner"])
    time.sleep(1.5)


def telemetry():
    query = "name,temperature.gpu,utilization.gpu,clocks.gr,clocks.mem,power.draw,power.limit,fan.speed"
    raw = run(["nvidia-smi", "--query-gpu=" + query, "--format=csv,noheader,nounits"])
    keys = ("name", "temperature", "usage", "core", "memory", "power", "limit", "fan")
    gpus = [dict(zip(keys, line.rsplit(", ", 7), strict=True)) for line in raw.splitlines()]
    if not gpus:
        raise RuntimeError("nvidia-smi 未返回 GPU 数据")
    return {"gpus": gpus}
