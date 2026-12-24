"""Intel Core i5-14600K DTS and RAPL telemetry via the signed PawnIO IntelMSR module."""
from contextlib import contextmanager
import ctypes as c
from ctypes import wintypes as w
from dataclasses import dataclass
from pathlib import Path
import re
import struct
import time
import winreg

from external_sensors import Reading
from monitor_options import SourceOptions
from system_monitor import CpuUsage


SOURCE = "内置 CPU"
MODULE = Path(__file__).resolve().parent / "vendor/PawnIO/IntelMSR.bin"
KERNEL = c.WinDLL("kernel32", use_last_error=True)
KERNEL.GetLogicalProcessorInformationEx.argtypes = [c.c_int, c.c_void_p, c.POINTER(w.DWORD)]
KERNEL.GetCurrentThread.restype = w.HANDLE
KERNEL.SetThreadAffinityMask.argtypes = [w.HANDLE, c.c_size_t]
KERNEL.SetThreadAffinityMask.restype = c.c_size_t


@dataclass(frozen=True)
class Core:
    mask: int
    label: str

    @property
    def key(self):
        return f"core.{(self.mask & -self.mask).bit_length() - 1}"


def core_topology():
    length = w.DWORD()
    KERNEL.GetLogicalProcessorInformationEx(0, None, c.byref(length))
    if c.get_last_error() != 122:
        raise c.WinError(c.get_last_error())
    buffer = c.create_string_buffer(length.value)
    if not KERNEL.GetLogicalProcessorInformationEx(0, buffer, c.byref(length)):
        raise c.WinError(c.get_last_error())
    data = buffer.raw
    entries = []
    offset = 0
    while offset < length.value:
        relationship, size = struct.unpack_from("<II", data, offset)
        if relationship != 0 or size < 48 or offset + size > length.value:
            raise ValueError("Windows 返回无效的物理核心拓扑")
        groups, mask, group = struct.unpack_from("<HQH", data, offset + 30)
        if groups != 1 or group != 0 or not mask:
            raise ValueError("14600K 核心不在预期的处理器组内")
        entries.append((mask, data[offset + 9]))
        offset += size
    classes = {efficiency for _, efficiency in entries}
    if not classes or len(classes) > 2:
        raise ValueError("Windows 未报告可识别的 14600K 物理核心")
    cores, counts = [], {}
    for mask, efficiency in sorted(entries):
        label = "核心" if len(classes) == 1 else ("P 核" if efficiency == max(classes) else "E 核")
        counts[label] = counts.get(label, 0) + 1
        cores.append(Core(mask, f"{label} {counts[label]}"))
    return cores


@contextmanager
def on_core(mask):
    thread = KERNEL.GetCurrentThread()
    previous = KERNEL.SetThreadAffinityMask(thread, mask)
    if not previous:
        raise c.WinError(c.get_last_error())
    try:
        yield
    finally:
        if not KERNEL.SetThreadAffinityMask(thread, previous):
            raise c.WinError(c.get_last_error())


def check(result, function, _args):
    if result < 0:
        raise OSError(f"{function.__name__} 失败，HRESULT 0x{result & 0xffffffff:08X}")
    return result


class IntelSensors:
    def __init__(self):
        path = r"SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall\PawnIO"
        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, path) as key:
            folder, _ = winreg.QueryValueEx(key, "InstallLocation")
        self.lib = c.WinDLL(str(Path(folder) / "PawnIOLib.dll"))
        integer = c.POINTER(c.c_uint64)
        self.lib.pawnio_open.argtypes = [c.POINTER(w.HANDLE)]
        self.lib.pawnio_load.argtypes = [w.HANDLE, c.c_char_p, c.c_size_t]
        self.lib.pawnio_execute.argtypes = [w.HANDLE, c.c_char_p, integer, c.c_size_t, integer,
                                           c.c_size_t, c.POINTER(c.c_size_t)]
        self.lib.pawnio_close.argtypes = [w.HANDLE]
        for fn in (self.lib.pawnio_open, self.lib.pawnio_load, self.lib.pawnio_execute, self.lib.pawnio_close):
            fn.restype = c.c_int32
            fn.errcheck = check
        blob = MODULE.read_bytes()
        self.handle = w.HANDLE()
        self.lib.pawnio_open(c.byref(self.handle))
        try:
            self.lib.pawnio_load(self.handle, blob, len(blob))
            self.energy_unit = 2.0 ** -((self._read(0x606) >> 8) & 31)
        except OSError:
            self.close()
            raise
        self.previous_energy = None

    def _read(self, register):
        value, count = c.c_uint64(), c.c_size_t()
        self.lib.pawnio_execute(self.handle, b"ioctl_read_msr", c.byref(c.c_uint64(register)), 1,
                                c.byref(value), 1, c.byref(count))
        if count.value != 1:
            raise OSError("IntelMSR 读取长度错误")
        return value.value

    def temperature(self, package):
        limit = (self._read(0x1A2) >> 16) & 255
        status = self._read(0x1B1 if package else 0x19C)
        if not limit or (not package and not status & (1 << 31)):
            raise ValueError("处理器未提供有效的温度读数")
        return f"{limit - ((status >> 16) & 0x7f)} °C"

    def power(self):
        energy = self._read(0x611) & 0xffffffff
        now = time.monotonic()
        previous = self.previous_energy
        self.previous_energy = now, energy
        if previous is None or now - previous[0] > 10:
            return "采样中"
        watts = ((energy - previous[1]) & 0xffffffff) * self.energy_unit / (now - previous[0])
        return f"{watts:.1f} W"

    def close(self):
        self.lib.pawnio_close(self.handle)


def core_usage(mask, logical_loads):
    return sum(load for i, load in enumerate(logical_loads) if mask & (1 << i)) / mask.bit_count()


class IntelCpuSource:
    name = SOURCE

    def __init__(self):
        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, r"HARDWARE\DESCRIPTION\System\CentralProcessor\0") as key:
            model, _ = winreg.QueryValueEx(key, "ProcessorNameString")
        self.supported = bool(re.search(r"\bi5-14600K\b", model, re.I))
        self.cores = core_topology() if self.supported else []
        self.labels = {"package.temp": "封装温度", "package.power": "封装功耗",
                       **{core.key: core.label + " 温度" for core in self.cores}}
        self.load_keys = {core.key + ".usage": core for core in self.cores}
        self.labels.update({key: core.label + " 占用" for key, core in self.load_keys.items()})
        self.overlay_labels = {"package.temp": "CPU temperature", "package.power": "CPU power"}
        for core in self.cores:
            short = core.label.replace(" 核 ", "").replace("核心 ", "CORE ")
            self.overlay_labels[core.key] = f"{short} temperature"
            self.overlay_labels[core.key + ".usage"] = f"{short} usage"
        self.usage = CpuUsage()
        defaults = SourceOptions(self.supported, frozenset(self.labels), frozenset())
        self.options = SourceOptions.load(self.name, defaults)
        self.sensor = None
        self.readings = {}
        self.status = "等待采样" if self.options.enabled else "未启用"

    def close(self):
        self.usage = CpuUsage()
        if self.sensor is not None:
            self.sensor.close()
            self.sensor = None

    def peak_clock_mhz(self):
        """Highest sampled physical-core ratio on the 14600K, using nominal 100 MHz BCLK."""
        if not self.supported or not self.options.enabled:
            raise ValueError("CPU 频率需要启用 i5-14600K 内置数据源")
        if self.sensor is None:
            self.sensor = IntelSensors()
        peak = 0
        for core in self.cores:
            with on_core(core.mask & -core.mask):
                peak = max(peak, (self.sensor._read(0x198) >> 8) & 0xff)
        if not peak:
            raise ValueError("IA32_PERF_STATUS 未报告核心倍频")
        return peak * 100

    def poll(self, now=None):
        if not self.supported:
            self.status = "此数据源支持 Intel Core i5-14600K"
            self.readings = {}
            return
        selected = self.options.monitored & self.labels.keys()
        values = {}
        errors = []
        loads = selected & self.load_keys.keys()
        if loads:
            try:
                logical = self.usage.read(time.monotonic() if now is None else now)
                for key in loads:
                    values[key] = ("采样中" if logical is None else
                                   f"{core_usage(self.load_keys[key].mask, logical):.1f}%")
            except (OSError, ValueError) as exc:
                errors.append(str(exc))
                self.usage.previous = None
                values.update(dict.fromkeys(loads, "读取失败"))
        else:
            self.usage.previous = None
        try:
            if selected - loads and self.sensor is None:
                self.sensor = IntelSensors()
            if "package.temp" in selected:
                values["package.temp"] = self.sensor.temperature(True)
            if "package.power" in selected:
                values["package.power"] = self.sensor.power()
            elif self.sensor is not None:
                self.sensor.previous_energy = None
            for core in self.cores:
                if core.key in selected:
                    with on_core(core.mask & -core.mask):
                        values[core.key] = self.sensor.temperature(False)
        except (OSError, ValueError) as exc:
            if self.sensor is not None:
                self.sensor.close()
                self.sensor = None
            errors.append(f"硬件读取失败 · 请检查 PawnIO 和管理员权限：{exc}")
            values.update(dict.fromkeys(selected - loads, "读取失败"))
        self.readings = {key: Reading("i5-14600K", label, values[key] if key in selected else "—")
                         for key, label in self.labels.items()}
        self.status = "；".join(errors) if errors else f"i5-14600K · {len(self.cores)} 个物理核心"
