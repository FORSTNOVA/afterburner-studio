import ctypes as c
from ctypes import wintypes as w
import time
from functools import lru_cache


kernel = c.WinDLL("kernel32", use_last_error=True)
U64 = c.c_uint64


class MemoryStatus(c.Structure):
    _fields_ = [("length", w.DWORD), ("load", w.DWORD)] + [
        (name, U64) for name in ("total", "available", "page_total", "page_available",
                                 "virtual_total", "virtual_available", "extended")
    ]


class ProcessMemory(c.Structure):
    _fields_ = [("size", w.DWORD), ("faults", w.DWORD)] + [
        (name, c.c_size_t) for name in ("peak_ws", "ws", "peak_paged_pool", "paged_pool",
                                         "peak_nonpaged_pool", "nonpaged_pool", "pagefile",
                                         "peak_pagefile", "commit", "private_ws")
    ] + [("shared_commit", U64)]


kernel.OpenProcess.argtypes = [w.DWORD, w.BOOL, w.DWORD]
kernel.OpenProcess.restype = w.HANDLE
kernel.CloseHandle.argtypes = [w.HANDLE]
kernel.K32GetProcessMemoryInfo.argtypes = [w.HANDLE, c.POINTER(ProcessMemory), w.DWORD]
kernel.GetSystemTimes.argtypes = [c.POINTER(U64)] * 3
kernel.GlobalMemoryStatusEx.argtypes = [c.POINTER(MemoryStatus)]


class ProcessorIdleInfo(c.Structure):
    _fields_ = [(name, U64) for name in ("idle", "c1", "c2", "c3")] + [
        ("transitions", w.DWORD * 3), ("padding", w.DWORD)]


query_idle = c.WinDLL("ntdll").NtQuerySystemInformationEx
query_idle.argtypes = [w.ULONG, c.c_void_p, w.ULONG, c.c_void_p, w.ULONG, c.POINTER(w.ULONG)]
query_idle.restype = c.c_int32
kernel.GetActiveProcessorGroupCount.restype = w.WORD
kernel.GetActiveProcessorCount.argtypes = [w.WORD]
kernel.GetActiveProcessorCount.restype = w.DWORD


@lru_cache(maxsize=1)
def idle_snapshot(tick):
    """The total and per-core readers share one Windows snapshot on the same UI tick."""
    ticks = []
    start = time.monotonic_ns()
    for group_id in range(kernel.GetActiveProcessorGroupCount()):
        group = w.WORD(group_id)
        count = kernel.GetActiveProcessorCount(group)
        buffer = (ProcessorIdleInfo * count)()
        length = w.ULONG()
        status = query_idle(42, c.byref(group), c.sizeof(group), buffer, c.sizeof(buffer), c.byref(length))
        if status < 0 or length.value != c.sizeof(buffer) or not count:
            raise OSError(f"读取处理器组 {group_id} 空闲时间失败：0x{status & 0xffffffff:08X}，{length.value} 字节")
        ticks.extend(row.idle for row in buffer)
    return (start + time.monotonic_ns()) // 2, tuple(ticks)


class CpuUsage:
    def __init__(self):
        self.previous = None

    def read(self, tick):
        stamp, idle = idle_snapshot(tick)
        previous = self.previous
        self.previous = stamp, idle
        if previous is None or stamp - previous[0] > 10_000_000_000:
            return None  # First reading after startup or a pause needs a second sample.
        elapsed = (stamp - previous[0]) / 100  # Windows idle time uses 100 ns units.
        if elapsed <= 0 or len(previous[1]) != len(idle):
            raise ValueError("CPU 采样窗口或处理器拓扑发生异常")
        loads = []
        for a, b in zip(previous[1], idle):
            if b < a:
                raise ValueError("逻辑处理器累计空闲时间倒退")
            # Independent kernel and wall-clock timestamps can straddle an idle transition.
            loads.append(max(0.0, 100 * (1 - (b - a) / elapsed)))
        return loads


def cpu_times():
    idle, system, user = U64(), U64(), U64()
    if not kernel.GetSystemTimes(c.byref(idle), c.byref(system), c.byref(user)):
        raise c.WinError(c.get_last_error())
    return idle.value, system.value + user.value


def physical_memory():
    info = MemoryStatus(c.sizeof(MemoryStatus))
    if not kernel.GlobalMemoryStatusEx(c.byref(info)):
        raise c.WinError(c.get_last_error())
    return info.total - info.available, info.total


def private_working_set(pid):
    handle = kernel.OpenProcess(0x1000, False, pid)  # PROCESS_QUERY_LIMITED_INFORMATION
    if not handle:
        raise c.WinError(c.get_last_error())
    try:
        info = ProcessMemory(c.sizeof(ProcessMemory))
        if not kernel.K32GetProcessMemoryInfo(handle, c.byref(info), info.size):
            raise c.WinError(c.get_last_error())
        if info.size != c.sizeof(ProcessMemory):
            raise OSError("当前 Windows 未提供进程私有工作集字段")
        return info.private_ws
    finally:
        kernel.CloseHandle(handle)
