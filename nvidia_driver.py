"""Windows x64 NVIDIA driver bindings used by the standalone console."""
import ctypes as c
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
import os

from exe_name import validate_exe


SYSTEM = Path(os.environ["SystemRoot"]) / "System32"
U32, PTR = c.c_uint32, c.c_void_p
WideName = c.c_wchar * 2048
FRL_FPS = 0x10835002


class Versioned(c.Structure):
    def __init__(self):
        super().__init__()
        self.version = c.sizeof(self) | (1 << 16)


class Profile(Versioned):
    _fields_ = [("version", U32), ("name", WideName), ("gpu", U32), ("predefined", U32),
                ("apps", U32), ("settings", U32)]


class Application(Versioned):
    _fields_ = [("version", U32), ("predefined", U32), ("name", WideName),
                ("friendly", WideName), ("launcher", WideName)]


class Value(c.Union):
    _fields_ = [("number", U32), ("binary", c.c_ubyte * 4100)]


class Setting(Versioned):
    _fields_ = [("version", U32), ("name", WideName), ("id", U32), ("type", U32),
                ("location", U32), ("predefined", U32), ("valid", U32),
                ("default", Value), ("current", Value)]


class DriverProfiles:
    def __init__(self):
        self.lib = c.CDLL(str(SYSTEM / "nvapi64.dll"))
        query = self.lib.nvapi_QueryInterface
        query.restype, query.argtypes = PTR, [U32]

        self.query = query
        bind = self.bind

        self.error_text = bind(0x6c2d048c, c.c_int, PTR)
        self.check(bind(0x0150e828)(), "初始化 NVAPI")
        self.create = bind(0x0694d52e, PTR)
        self.destroy = bind(0xdad9cff8, PTR)
        self.load = bind(0x375dbd6b, PTR)
        self.save = bind(0xfcbc7e14, PTR)
        self.find = bind(0xeee566b2, PTR, c.c_wchar_p, PTR, PTR)
        self.create_profile = bind(0xcc176068, PTR, PTR, PTR)
        self.add_app = bind(0x4347a9de, PTR, PTR, PTR)
        self.info = bind(0x61cd6fd6, PTR, PTR, PTR)
        self.global_profile = bind(0x617bff9f, PTR, PTR)
        self.get = bind(0x73bf8338, PTR, PTR, U32, PTR)
        self.set = bind(0x577dd202, PTR, PTR, PTR)
        self.restore = bind(0x53f0381e, PTR, PTR, U32)

    def bind(self, key, *types):
        address = self.query(key)
        if not address:
            raise RuntimeError(f"NVIDIA 驱动缺少 NVAPI 接口 0x{key:08X}")
        return c.CFUNCTYPE(c.c_int, *types)(address)

    def check(self, rc, action):
        if rc:
            msg = c.create_string_buffer(64)
            self.error_text(rc, msg)
            raise RuntimeError(f"{action}失败：{msg.value.decode('mbcs')} ({rc})")

    @contextmanager
    def session(self):
        handle = PTR()
        self.check(self.create(c.byref(handle)), "创建驱动配置会话")
        try:
            self.check(self.load(handle), "加载驱动配置")
            yield handle
        finally:
            self.check(self.destroy(handle), "关闭驱动配置会话")

    def lookup(self, session, exe):
        handle, app = PTR(), Application()
        rc = self.find(session, exe, c.byref(handle), c.byref(app))
        if rc == -166:
            return None
        self.check(rc, "查找游戏配置")
        return handle

    def read(self, exe):
        validate_exe(exe)
        with self.session() as session:
            handle = self.lookup(session, exe)
            has_profile = handle is not None
            if not has_profile:
                handle = PTR()
                self.check(self.global_profile(session, c.byref(handle)), "读取当前全局配置")
            profile, setting = Profile(), Setting()
            self.check(self.info(session, handle, c.byref(profile)), "读取配置名称")
            rc = self.get(session, handle, FRL_FPS, c.byref(setting))
            # An absent FRL_FPS has the SDK-defined FRL_FPS_DEFAULT (disabled).
            if rc == -160:
                fps = 0
            else:
                self.check(rc, "读取帧率上限")
                fps = setting.current.number
            return profile.name, profile.apps if has_profile else 0, fps

    def write(self, exe, fps):
        validate_exe(exe)
        if fps is not None and (type(fps) is not int or fps != 0 and not 20 <= fps <= 1000):
            raise ValueError("帧率须为 20–1000 的整数，或 0（关闭）")
        with self.session() as session:
            handle = self.lookup(session, exe)
            if handle is None:
                if fps is None:
                    return self.read(exe)
                handle, profile, app = PTR(), Profile(), Application()
                profile.name, app.name = "Afterburner Studio - " + exe, exe
                self.check(self.create_profile(session, c.byref(profile), c.byref(handle)), "创建游戏配置")
                self.check(self.add_app(session, handle, c.byref(app)), "关联游戏")
            if fps is None:
                self.check(self.restore(session, handle, FRL_FPS), "恢复驱动默认限帧")
            else:
                setting = Setting()
                setting.id, setting.current.number = FRL_FPS, fps
                self.check(self.set(session, handle, c.byref(setting)), "设置帧率上限")
            self.check(self.save(session), "保存驱动配置")
        result = self.read(exe)
        if fps is not None and result[2] != fps:
            raise RuntimeError(f"期望 {fps} FPS，驱动读回 {result[2]} FPS")
        return result


class ClockOffset(c.Structure):
    _fields_ = [("version", U32), ("domain", U32), ("pstate", U32),
                ("offset", c.c_int), ("minimum", c.c_int), ("maximum", c.c_int)]


class Pci(c.Structure):
    _fields_ = [("legacy", c.c_char * 16), ("domain", U32), ("bus", U32), ("device", U32),
                ("device_id", U32), ("subsystem", U32), ("bus_id", c.c_char * 32)]


@dataclass(frozen=True)
class MemoryOffset:
    current: float
    minimum: int
    maximum: int

    @classmethod
    def from_nvml(cls, info, pci):
        # NVML uses two offset units per MHz on the NVIDIA memory-clock scale.
        low, high = -(info.minimum // -2), info.maximum // 2
        if (pci.device_id, pci.subsystem) == (0x2C0510DE, 0x205C10DE):
            # This board's Afterburner 4.6.6 MACM slider reports -502296..3000000 kHz.
            low, high = max(low, -502), min(high, 3000)
        return cls(info.offset / 2, low, high)

    @property
    def text(self):
        return f"{self.current:+g}" if self.current else "0"

    @property
    def limits(self):
        return f"{self.minimum:+d} 至 {self.maximum:+d} MHz"

    def raw_input(self, text):
        # An existing odd NVML value can represent a half MHz. Reapplying it is lossless.
        if text.strip() == self.text:
            return int(2 * self.current)
        try:
            mhz = int(text)
        except ValueError as exc:
            raise ValueError("显存偏移请输入整数 MHz") from exc
        if not self.minimum <= mhz <= self.maximum:
            raise ValueError(f"显存偏移范围为 {self.limits}")
        return 2 * mhz


class DeviceMemory(c.Structure):
    _fields_ = [("version", U32)] + [(name, c.c_uint64) for name in ("total", "reserved", "free", "used")]


class GPU:
    def __init__(self):
        self.lib = c.CDLL(str(SYSTEM / "nvml.dll"))
        self.lib.nvmlErrorString.restype = c.c_char_p
        self.call("nvmlInit_v2")
        self.device = PTR()
        self.call("nvmlDeviceGetHandleByIndex_v2", 0, c.byref(self.device))

    def call(self, name, *args):
        rc = getattr(self.lib, name)(*args)
        if rc:
            raise RuntimeError(f"{name}: {self.lib.nvmlErrorString(rc).decode()} ({rc})")

    def scalar(self, name, *args):
        v = U32()
        self.call(name, self.device, *args, c.byref(v))
        return v.value

    def utilization(self):
        util = (U32 * 2)()
        self.call("nvmlDeviceGetUtilizationRates", self.device, c.byref(util))
        return util[0]

    def telemetry(self):
        return (self.scalar("nvmlDeviceGetTemperature", 0), self.utilization(),
                self.scalar("nvmlDeviceGetPowerUsage") / 1000, self.scalar("nvmlDeviceGetClockInfo", 0))

    def clock(self, domain):
        info = ClockOffset((1 << 24) | c.sizeof(ClockOffset), domain, 0)
        self.call("nvmlDeviceGetClockOffsets", self.device, c.byref(info))
        return info

    def pci_info(self):
        pci = Pci()
        self.call("nvmlDeviceGetPciInfo_v3", self.device, c.byref(pci))
        return pci

    def uuid(self):
        value = c.create_string_buffer(96)
        self.call("nvmlDeviceGetUUID", self.device, value, len(value))
        return value.value.decode("ascii")

    def fan_setting(self, index):
        policy = self.scalar("nvmlDeviceGetFanControlPolicy_v2", index)
        if policy == 0:
            return None  # The current tachometer reading is not a fixed target.
        if policy == 1:
            return self.scalar("nvmlDeviceGetTargetFanSpeed", index)
        raise RuntimeError(f"风扇 {index} 返回未知控制策略 {policy}")

    def fan_limits(self):
        low, high = U32(), U32()
        self.call("nvmlDeviceGetMinMaxFanSpeed", self.device, c.byref(low), c.byref(high))
        return low.value, high.value

    def memory_offset(self):
        return MemoryOffset.from_nvml(self.clock(2), self.pci_info())

    def set_memory_offset(self, text):
        setting = self.memory_offset()
        raw = setting.raw_input(text)
        if raw != 2 * setting.current:
            self.set_value("memory", raw)

    def memory(self):
        info = DeviceMemory((2 << 24) | c.sizeof(DeviceMemory))
        self.call("nvmlDeviceGetMemoryInfo_v2", self.device, c.byref(info))
        return info.used, info.total

    def power_range(self):
        lo, hi = U32(), U32()
        self.call("nvmlDeviceGetPowerManagementLimitConstraints", self.device, c.byref(lo), c.byref(hi))
        return lo.value / 1000, hi.value / 1000

    def fan(self, index, percent):
        if not 0 <= index < self.scalar("nvmlDeviceGetNumFans"):
            raise ValueError("风扇编号无效")
        if percent is None:
            self.call("nvmlDeviceSetDefaultFanSpeed_v2", self.device, index)
            if self.scalar("nvmlDeviceGetFanControlPolicy_v2", index) != 0:
                raise RuntimeError("驱动未恢复自动风扇策略")
        else:
            low, high = self.fan_limits()
            if not low <= percent <= high:
                raise ValueError(f"风扇范围 {low}–{high}%")
            self.call("nvmlDeviceSetFanSpeed_v2", self.device, index, percent)
            if self.scalar("nvmlDeviceGetTargetFanSpeed", index) != percent:
                raise RuntimeError("风扇目标转速读回不一致")

    def set_value(self, kind, val):
        if kind in ("core", "memory"):
            domain = {"core": 0, "memory": 2}[kind]
            info = self.clock(domain)
            if not info.minimum <= val <= info.maximum:
                raise ValueError(f"超出驱动范围 {info.minimum}–{info.maximum} MHz")
            info.offset = val
            self.call("nvmlDeviceSetClockOffsets", self.device, c.byref(info))
            actual = self.clock(domain).offset
        elif kind == "power":
            lo, hi = self.power_range()
            if not lo <= val <= hi:
                raise ValueError(f"功耗范围 {lo:g}–{hi:g} W")
            self.call("nvmlDeviceSetPowerManagementLimit", self.device, round(val * 1000))
            actual = self.scalar("nvmlDeviceGetPowerManagementLimit") / 1000
        else:
            raise ValueError(f"未知调校项 {kind}")
        if actual != val:
            raise RuntimeError(f"{kind} 写入后期望 {val}，驱动读回 {actual}")
