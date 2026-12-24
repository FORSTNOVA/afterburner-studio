"""Read snapshots published by optional Windows sensor tools (no writer or service)."""
import _winapi as win
import ctypes
from ctypes import wintypes
from dataclasses import dataclass
import math
import struct
import time


AIDA_MAP = "AIDA64_SensorValues"
HWI_MAP = r"Global\HWiNFO_SENS_SM2"
HWI_MUTEX = r"Global\HWiNFO_SM2_MUTEX"
HEADER = struct.Struct("<4sIIq6I")
MAX_MAP = 16 * 1024 * 1024
open_mutex = ctypes.WinDLL("kernel32", use_last_error=True).OpenMutexW
open_mutex.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.LPCWSTR]
open_mutex.restype = wintypes.HANDLE


@dataclass(frozen=True, slots=True)
class Reading:
    group: str
    label: str
    value: str


def snapshot(name, *, hwinfo=False):
    handle = win.OpenFileMapping(win.FILE_MAP_READ, False, name)
    try:
        address = win.MapViewOfFile(handle, win.FILE_MAP_READ, 0, 0, 0)
        try:
            size = win.VirtualQuerySize(address)
            if hwinfo:
                if size < HEADER.size:
                    raise ValueError("HWiNFO 共享内存头不完整")
                header = HEADER.unpack(ctypes.string_at(address, HEADER.size))
                offset, stride, count = header[-3:]
                used = max(HEADER.size + (4 if header[2] >= 1 else 0), offset + stride * count)
                if used > size:
                    raise ValueError("HWiNFO 读数区段超出映射范围")
                size = used
            if size > MAX_MAP:
                raise ValueError(f"共享内存超过 {MAX_MAP // 2**20} MiB")
            return ctypes.string_at(address, size)
        finally:
            win.UnmapViewOfFile(address)
    finally:
        win.CloseHandle(handle)


def parse_aida(data):
    from xml.etree import ElementTree as ET

    end = data.find(b"\0")
    if end < 0:
        raise ValueError("AIDA64 共享内存缺少结束符")
    # AIDA64 publishes ANSI XML fragments rather than a document with a single root.
    content = data[:end].decode("mbcs")
    try:
        root = ET.fromstring("<sensors>" + content + "</sensors>")
    except ET.ParseError as exc:
        raise ValueError(f"AIDA64 共享内存 XML 格式错误：{exc}") from exc
    result = {}
    units = {"temp": "°C", "fan": "RPM", "volt": "V", "pwr": "W", "curr": "A"}
    for node in root:
        sensor_id, label, value = (node.findtext(k) for k in ("id", "label", "value"))
        if not sensor_id or not label or value is None:
            raise ValueError(f"AIDA64 {node.tag} 缺少 id、label 或 value")
        key = f"{node.tag}:{sensor_id}"
        if key in result:
            raise ValueError(f"AIDA64 传感器 ID 重复：{key}")
        unit = node.findtext("unit")
        if unit is None:
            unit = units.get(node.tag, "")
        if unit and value.strip().replace(".", "", 1).replace(",", "", 1).lstrip("+-").isdigit():
            value = f"{value} {unit}"
        result[key] = Reading(node.tag, label, value)
    return result


def parse_hwinfo(data):
    if len(data) < HEADER.size:
        raise ValueError("HWiNFO 共享内存头不完整")
    sig, version, rev, stamp, so, ss, ns, ro, rs, nr = HEADER.unpack_from(data)
    if sig in (b"DEAD", b"DAED"):
        raise ValueError("HWiNFO 已停止共享")
    if sig != b"HWiS" or version not in (1, 2):
        raise ValueError(f"HWiNFO 共享格式无法识别：{sig!r} v{version}")
    head_size = HEADER.size + (4 if rev >= 1 else 0)
    if (so < head_size or ss < (392 if version == 2 else 264)
            or rs < (460 if version == 2 else 316) or so + ns * ss > ro or ro + nr * rs > len(data)):
        raise ValueError("HWiNFO 传感器区段或记录长度无效")
    if rev >= 1:
        period, = struct.unpack_from("<I", data, HEADER.size)
        if time.time() - stamp > max(30, 3 * period / 1000):
            raise ValueError("HWiNFO 传感器读数已停止更新")

    def name(offset, size, encoding):
        return data[offset:offset + size].split(b"\0", 1)[0].decode(encoding)

    encoding = "utf-8" if version == 2 else "mbcs"
    sensors = []
    for i in range(ns):
        p = so + i * ss
        sid, instance = struct.unpack_from("<II", data, p)
        title = name(p + (264 if version == 2 else 136), 128, encoding)
        sensors.append((sid, instance, title))
    result = {}
    for i in range(nr):
        p = ro + i * rs
        kind, index, rid = struct.unpack_from("<III", data, p)
        if index >= ns:
            raise ValueError("HWiNFO 读数引用了未知设备")
        sid, instance, group = sensors[index]
        key = f"{sid:X}:{instance}:{kind}:{rid:X}"
        if key in result:
            raise ValueError(f"HWiNFO 传感器 ID 重复：{key}")
        label = name(p + (316 if version == 2 else 140), 128, encoding)
        unit = name(p + (444 if version == 2 else 268), 16, encoding)
        value, = struct.unpack_from("<d", data, p + 284)
        text = f"{value:.2f}".rstrip("0").rstrip(".") if math.isfinite(value) else "无读数"
        result[key] = Reading(group, label, f"{text} {unit}".rstrip())
    return result


def read_hwinfo():
    mutex = open_mutex(win.SYNCHRONIZE | 1, False, HWI_MUTEX)
    if not mutex:
        raise ctypes.WinError(ctypes.get_last_error())
    try:
        state = win.WaitForSingleObject(mutex, 20)
        if state == win.WAIT_TIMEOUT:
            raise TimeoutError("HWiNFO 正在刷新共享内存")
        try:
            if state == win.WAIT_ABANDONED_0:
                raise ValueError("HWiNFO 共享进程异常退出")
            data = snapshot(HWI_MAP, hwinfo=True)
        finally:
            win.ReleaseMutex(mutex)
    finally:
        win.CloseHandle(mutex)
    return parse_hwinfo(data)


def read_aida():
    return parse_aida(snapshot(AIDA_MAP))


READERS = {"AIDA64": read_aida, "HWiNFO": read_hwinfo}
