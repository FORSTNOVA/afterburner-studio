"""Per-user GPU slots. Only confirmed driver settings are persisted."""
from dataclasses import dataclass, asdict
import json
import re
import winreg

from monitor_options import REGISTRY_KEY
from vf_driver import SLOTS, apply_curve, curve_tables, validate_delta


SLOT_COUNT = 5
PROFILE_KEY = REGISTRY_KEY + r"\GpuProfiles"


def profile_name(text):
    if not isinstance(text, str) or not 1 <= len(text.strip()) <= 24 or not text.isprintable():
        raise ValueError("档位名称需为 1 至 24 个可显示字符")
    return text.strip()


@dataclass(frozen=True)
class Settings:
    uuid: str
    core_mhz: int
    memory_raw: int  # Keep the native half-MHz unit, including odd values.
    power_mw: int
    fans: tuple[int | None, ...]
    curve: tuple[tuple[int, int, int], ...]  # NVAPI slot, microvolts, offset in kHz

    @classmethod
    def parse(cls, data):
        if not isinstance(data, dict) or data.keys() != cls.__annotations__.keys():
            raise ValueError("显卡档位字段无效")
        if not isinstance(data["uuid"], str) or not re.fullmatch(
                r"GPU-[0-9a-fA-F]{8}(?:-[0-9a-fA-F]{4}){3}-[0-9a-fA-F]{12}", data["uuid"]):
            raise ValueError("档位中的显卡标识无效")
        if any(type(data[k]) is not int for k in ("core_mhz", "memory_raw", "power_mw")):
            raise ValueError("档位中的频率或功耗格式无效")
        fans = data["fans"]
        if not isinstance(fans, list) or any(v is not None and (type(v) is not int or not 0 <= v <= 100)
                                             for v in fans):
            raise ValueError("档位风扇策略无效")
        rows = data["curve"]
        if not isinstance(rows, list) or not 2 <= len(rows) <= SLOTS:
            raise ValueError("档位曲线节点数量无效")
        last_slot, last_uv = -1, 0
        for row in rows:
            if (not isinstance(row, list) or len(row) != 3 or any(type(n) is not int for n in row)
                    or not last_slot < row[0] < SLOTS or row[1] <= last_uv):
                raise ValueError("档位曲线节点格式或顺序无效")
            last_slot, last_uv, _ = row
        return cls(data["uuid"], data["core_mhz"], data["memory_raw"], data["power_mw"],
                   tuple(fans), tuple(map(tuple, rows)))

    def preview(self):
        first = (f"P0 核心 {self.core_mhz:+d} MHz    显存 {self.memory_raw / 2:+g} MHz"
                 f"    功耗上限 {self.power_mw / 1000:g} W")
        offsets = [row[2] / 1000 for row in self.curve]
        lo, hi = min(offsets), max(offsets)
        span = f"{lo:+g}" if lo == hi else f"{lo:+g} 至 {hi:+g}"
        second = f"VF {len(offsets)} 点  {span} MHz"
        if self.fans:
            modes = ["自动" if speed is None else f"{speed}%" for speed in self.fans]
            second += "    风扇 " + " / ".join(modes)
        return first, second


@dataclass(frozen=True)
class Slot:
    name: str
    settings: Settings

    @classmethod
    def decode(cls, raw):
        data = json.loads(raw)
        if not isinstance(data, dict) or data.keys() != {"name", "settings"}:
            raise ValueError("档位数据格式无效")
        return cls(profile_name(data["name"]), Settings.parse(data["settings"]))

    def preview(self):
        return self.name, *self.settings.preview()


def load_slots():
    try:
        key = winreg.OpenKey(winreg.HKEY_CURRENT_USER, PROFILE_KEY)
    except FileNotFoundError:
        return {}  # First use, before any slot has been saved.
    slots = {}
    with key:
        for i in range(winreg.QueryInfoKey(key)[1]):
            number, value, kind = winreg.EnumValue(key, i)
            if number not in ("1", "2", "3", "4", "5") or kind != winreg.REG_SZ:
                raise ValueError(f"显卡档位 {number} 注册表格式无效")
            try:
                slots[int(number)] = Slot.decode(value)
            except ValueError as exc:
                raise ValueError(f"{number} 号档读取失败，{exc}") from exc
    return slots


def write_slot(number, slot):
    # A single registry value commits both the display name and the complete curve.
    if type(number) is not int or not 1 <= number <= SLOT_COUNT:
        raise ValueError("显卡档位范围为 1 至 5")
    with winreg.CreateKeyEx(winreg.HKEY_CURRENT_USER, PROFILE_KEY, 0, winreg.KEY_SET_VALUE) as key:
        if slot is None:
            winreg.DeleteValue(key, str(number))
        else:
            raw = json.dumps(asdict(slot), ensure_ascii=False, separators=(",", ":"))
            winreg.SetValueEx(key, str(number), 0, winreg.REG_SZ, raw)
    saved = load_slots()
    if saved.get(number) != slot:
        raise RuntimeError(f"{number} 号档保存后读回不一致")
    return saved


def snapshot(gpu, device):
    points, _ = curve_tables(device)
    return Settings(gpu.uuid(), gpu.clock(0).offset, gpu.clock(2).offset,
                    gpu.scalar("nvmlDeviceGetPowerManagementLimit"),
                    tuple(gpu.fan_setting(i) for i in range(gpu.scalar("nvmlDeviceGetNumFans"))),
                    tuple((p.slot, p.uv, p.delta) for p in points))


def check_curve(points, curve):
    if [(p.slot, p.uv) for p in points] != [(slot, uv) for slot, uv, _ in curve]:
        raise ValueError("VF 节点编号或电压与当前驱动不一致，请重新保存档位")
    for point, (_, _, delta) in zip(points, curve):
        validate_delta(point, delta)


def preflight(gpu, device, current, target):
    if target.uuid != current.uuid:
        raise ValueError("该档位属于另一张显卡，未应用")
    if len(target.fans) != len(current.fans):
        raise ValueError("档位风扇数量与显卡不一致")
    if any(speed is not None for speed in target.fans):
        low, high = gpu.fan_limits()
        for i, speed in enumerate(target.fans):
            if speed is not None and not low <= speed <= high:
                raise ValueError(f"风扇 {i} 目标超出驱动范围 {low}–{high}%")
    core = gpu.clock(0)
    if not core.minimum <= target.core_mhz <= core.maximum:
        raise ValueError("档位核心偏移超出当前驱动范围")
    memory = gpu.memory_offset()
    if not memory.minimum <= target.memory_raw / 2 <= memory.maximum:
        raise ValueError(f"档位显存偏移超出范围 {memory.limits}")
    low, high = gpu.power_range()
    if not low <= target.power_mw / 1000 <= high:
        raise ValueError("档位功耗上限超出当前驱动范围")
    check_curve(curve_tables(device)[0], target.curve)


def _write(gpu, device, current, target):
    if current.power_mw != target.power_mw:
        gpu.set_value("power", target.power_mw / 1000)
    if current.core_mhz != target.core_mhz:
        gpu.set_value("core", target.core_mhz)
    if current.memory_raw != target.memory_raw:
        gpu.set_value("memory", target.memory_raw)
    # P0 changes can alter the VF table. Read it again before writing any nodes.
    points, _ = curve_tables(device)
    check_curve(points, target.curve)
    deltas = [delta for _, _, delta in target.curve]
    if [p.delta for p in points] != deltas:
        apply_curve(device, points, deltas)
    for i, speed in enumerate(target.fans):
        if current.fans[i] != speed:
            gpu.fan(i, speed)
    result = snapshot(gpu, device)
    if result != target:
        raise RuntimeError("应用后驱动读回与显卡档位不一致")
    return result


def apply_settings(gpu, device, target):
    before = snapshot(gpu, device)
    preflight(gpu, device, before, target)
    if before == target:
        return before
    try:
        return _write(gpu, device, before, target)
    except (ValueError, RuntimeError, OSError, AttributeError) as error:
        try:
            partial = snapshot(gpu, device)
            if partial.uuid != before.uuid:
                raise RuntimeError("显卡已变化，停止写入")
            _write(gpu, device, partial, before)
        except (ValueError, RuntimeError, OSError, AttributeError) as recovery:
            raise RuntimeError(f"应用失败（{error}），恢复原参数也失败（{recovery}），请检查显卡") from recovery
        raise RuntimeError(f"应用失败（{error}），已恢复并核对原参数") from error
