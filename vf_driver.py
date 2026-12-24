"""Driver-side NVIDIA V/F points and one-shot OC Scanner (64-bit NVAPI)."""
import ctypes as c
from dataclasses import dataclass
from queue import SimpleQueue

from nvidia_driver import PTR, U32

U8 = c.c_ubyte
I32 = c.c_int32
SLOTS = 255


class Packet(c.Structure):
    def __init__(self):
        super().__init__()
        self.version = c.sizeof(self) | (self.revision << 16)

    revision = 1


class VfDevice:
    def __init__(self, api, gpu):
        self.api = api
        pci = gpu.pci_info()
        handles, count = (PTR * 64)(), U32()
        api.check(api.bind(0xE5AC921F, PTR, PTR)(handles, c.byref(count)), "枚举 NVIDIA 显卡")
        matches = []
        for handle in handles[:count.value]:
            bus, slot = U32(), U32()
            api.check(api.bind(0x1BE0B8E5, PTR, PTR)(handle, c.byref(bus)), "读取 PCI 总线")
            api.check(api.bind(0x2A0A350F, PTR, PTR)(handle, c.byref(slot)), "读取 PCI 设备号")
            if (bus.value, slot.value) == (pci.bus, pci.device):
                matches.append(handle)
        if len(matches) != 1:
            raise RuntimeError(f"NVAPI 无法唯一匹配显卡 {pci.bus_id.decode()}")
        self.handle, = matches

    def call(self, function, name, packet):
        self.api.check(self.api.bind(function, PTR, PTR)(self.handle, c.byref(packet)), name)

    def core_voltage_mv(self):
        status = VoltRailsStatus()
        self.call(0x465F9BCF, "读取 GPU 核心电压", status)
        uv = status.core_low | (status.core_high << 32)
        if uv == 0:
            raise RuntimeError("驱动未返回有效的 GPU 核心电压")
        return uv / 1000


class VoltRailsStatus(Packet):
    # NVAPI client voltage rails v1, core microvolts at byte offset 0x28.
    _fields_ = [("version", U32), ("reserved", U32 * 9), ("core_low", U32),
                ("core_high", U32), ("tail", U32 * 7)]


class InfoPoint(c.Structure):
    _fields_ = [("kind", U32), ("voltage_based", U8), ("reserved", U8 * 16)]


class StatusPoint(c.Structure):
    _fields_ = [("kind", U32), ("khz", U32), ("uv", U32), ("reserved", U8 * 16)]


class ControlPoint(c.Structure):
    _fields_ = [("kind", U32), ("reserved", U8 * 16), ("delta", I32), ("tail", U8 * 12)]


class PointTable(Packet):
    _fields_ = [("version", U32), ("mask", U32 * 8), ("reserved", U8 * 32)]


class Info(PointTable):
    _fields_ = [("points", InfoPoint * SLOTS)]


class Status(PointTable):
    _fields_ = [("points", StatusPoint * SLOTS)]


class Control(PointTable):
    revision = 2
    _fields_ = [("points", ControlPoint * SLOTS)]


@dataclass(frozen=True)
class Point:
    slot: int
    uv: int
    khz: int
    delta: int

    @property
    def base(self):
        return self.khz - self.delta


def curve_tables(device):
    info, status, control = Info(), Status(), Control()
    device.call(0x507B4B59, "读取 VF 节点能力", info)
    status.mask[:] = control.mask[:] = info.mask[:]
    device.call(0x21537AD4, "读取 VF 电压与频率", status)
    device.call(0x23F1B133, "读取 VF 逐点偏移", control)
    points = []
    for i, item in enumerate(info.points):
        bit = 1 << (i % 32)
        if info.mask[i//32] & bit and item.kind == 0 and item.voltage_based:
            if not (status.mask[i//32] & control.mask[i//32] & bit):
                raise RuntimeError(f"驱动未返回 VF 节点 {i}")
            point = status.points[i]
            if not point.uv or not point.khz or point.kind != 0 or control.points[i].kind != 0:
                raise RuntimeError(f"驱动返回无效 VF 节点 {i}")
            points.append(Point(i, point.uv, point.khz, control.points[i].delta))
    if len(points) < 2 or any(a.uv >= b.uv for a,b in zip(points, points[1:])):
        raise RuntimeError("驱动返回的可编辑核心 VF 曲线无效")
    return tuple(points), control


def validate_delta(point, delta):
    if not min(-1500000, point.delta) <= delta <= max(500000, point.delta):
        raise ValueError(f"{point.uv/1000:g} mV 节点超出统一面板的偏移范围（−1500 至 +500 MHz）")


def apply_curve(device, original, deltas):
    for point, delta in zip(original, deltas, strict=True):
        if point.delta != delta:
            validate_delta(point, delta)
    return _write_offsets(device, original, deltas)


def restore_scan_curve(device, scan):
    """Restore driver-generated offsets for every editable core slot."""
    live, _ = curve_tables(device)
    offsets = dict(scan)
    missing = [p.slot for p in live if p.slot not in offsets]
    if missing:
        raise RuntimeError(f"扫描结果缺少 {len(missing)} 个核心节点，无法恢复完整曲线")
    target = [offsets[p.slot] for p in live]
    return _restore_offsets(device, live, target)


def restore_zero_curve(device):
    live, _ = curve_tables(device)
    return _restore_offsets(device, live, [0] * len(live))


def _restore_offsets(device, live, target):
    if all(p.delta == d for p,d in zip(live,target)):
        return live
    return _write_offsets(device, live, target)


def _write_offsets(device, original, deltas):
    live, table = curve_tables(device)
    if [(p.slot,p.uv,p.delta) for p in live] != [(p.slot,p.uv,p.delta) for p in original]:
        raise RuntimeError("显卡曲线已被其他程序更改，请重新读取后再编辑")
    table.mask[:] = [0] * 8
    for point, delta in zip(original, deltas, strict=True):
        if point.delta != delta:
            table.points[point.slot].delta = delta
            table.mask[point.slot//32] |= 1 << (point.slot % 32)
    if not any(table.mask):
        raise ValueError("没有待应用的曲线改动")
    device.call(0x0733E009, "应用 VF 逐点偏移", table)
    result, _ = curve_tables(device)
    if [(p.slot,p.uv,p.delta) for p in result] != [(p.slot,p.uv,d) for p,d in zip(original,deltas)]:
        raise RuntimeError("驱动已接受写入，但逐点读回与请求不同，请重新读取检查")
    return result


class ScanRequest(Packet):
    _fields_ = [("version", U32), ("reserved", U8 * 64)]


class OcConfig(Packet):
    _fields_ = [("version", U32), ("manual", U8), ("graphics", I32), ("memory", I32),
                ("voltage", U8), ("thermal", I32), ("power", U32), ("persistence", U32),
                ("manual_scan", U8), ("reserved", U8 * 10240), ("tail", U8 * 64)]


class CallbackContext(c.Structure):
    _fields_ = [("parameter", PTR), ("reserved", U8 * 64)]


class ScanResult(c.Structure):
    _fields_ = [("status", U32), ("timestamp", c.c_uint64), ("memory", U32), ("graphics", U32),
                ("policy", U32), ("offsets", Control), ("stable", U8), ("reserved", U8 * 64)]


class Completion(c.Structure):
    _fields_ = [("result", ScanResult), ("reserved", U8 * 64)]


class ScanPayload(c.Union):
    _fields_ = [("progress", U8), ("completion", Completion)]


class ScanEvent(c.Structure):
    _fields_ = [("context", CallbackContext), ("kind", U32), ("data", ScanPayload), ("reserved", U8 * 64)]


Notify = c.CFUNCTYPE(None, PTR, c.POINTER(ScanEvent))


class Subscription(Packet):
    _fields_ = [("version", U32), ("context", CallbackContext), ("notify", Notify), ("reserved", U8 * 64)]


class Scanner:
    def __init__(self, device):
        self.device = device
        config = OcConfig()
        device.call(0x210F1841, "查询驱动 OC Scanner 能力", config)
        if not config.manual_scan:
            raise RuntimeError("当前显卡或驱动不支持手动启动 OC Scanner")
        self.events = SimpleQueue()
        self.subscription = Subscription()
        self.subscription.notify = Notify(self._receive)
        device.call(0x1CB41116, "订阅驱动扫描进度", self.subscription)

    def _receive(self, handle, ptr):
        # The driver owns the event memory only until this callback returns.
        event = ptr.contents
        if event.kind == 0:
            self.events.put(("progress", event.data.progress))
        elif event.kind == 1:
            r = event.data.completion.result
            offsets = ()
            if r.status & 4 and not r.status & (8 | 16):
                offsets = tuple((i,p.delta) for i,p in enumerate(r.offsets.points)
                                if r.offsets.mask[i//32] & (1 << (i%32)) and p.kind == 0)
            self.events.put(("result", r.status, r.graphics, r.memory, bool(r.stable), offsets))
        else:
            self.events.put(("error", f"无法识别的驱动扫描事件 {event.kind}"))

    def start(self):
        self.device.call(0xBC4AEE25, "启动驱动 OC Scanner", ScanRequest())

    def stop(self):
        self.device.call(0xC28B73DE, "停止驱动 OC Scanner", ScanRequest())

    def request_result(self):
        self.device.call(0x593E8E72, "读取驱动保存的扫描结果", ScanRequest())
