"""Read process lifetimes independently of foreground windows and frame events."""
import ctypes as c
from ctypes import wintypes as w
from typing import NamedTuple


class Process(NamedTuple):
    pid: int
    created: int  # Windows FILETIME, also distinguishes reused PIDs
    name: str
    parent: int


class ProcessInfo(c.Structure):
    # Prefix of SYSTEM_PROCESS_INFORMATION through InheritedFromUniqueProcessId.
    _fields_ = [("next", w.ULONG), ("threads", w.ULONG), ("accounting", c.c_byte * 24),
                ("created", c.c_int64), ("times", c.c_int64 * 2), ("length", w.USHORT),
                ("capacity", w.USHORT), ("name", c.c_void_p), ("priority", w.LONG),
                ("pid", c.c_size_t), ("parent", c.c_size_t)]


query_processes = c.WinDLL("ntdll").NtQuerySystemInformation
query_processes.argtypes = [w.ULONG, c.c_void_p, w.ULONG, c.POINTER(w.ULONG)]
query_processes.restype = c.c_int32


def process_snapshot():
    size = 1024 * 1024
    used = w.ULONG()
    while True:
        buffer = c.create_string_buffer(size)
        status = query_processes(5, buffer, size, c.byref(used))
        if status != -1073741820:  # STATUS_INFO_LENGTH_MISMATCH
            break
        size = used.value + 65536
    if status < 0:
        raise OSError(f"读取进程列表失败：0x{status & 0xffffffff:08X}")
    offset = 0
    result = {}
    while True:
        p = ProcessInfo.from_buffer(buffer, offset)
        if p.length:
            result[p.pid] = Process(p.pid, p.created, c.wstring_at(p.name, p.length // 2), p.parent)
        if not p.next:
            return result
        offset += p.next


def game_groups(processes, targets):
    names = {name.casefold() for name in targets}
    suite = {name for name in names if name.startswith("3dmark") and name.endswith(".exe")}
    if suite:
        suite.add("3dmark.exe")
        names.add("3dmark.exe")
    groups = {}
    for p in processes.values():
        name = p.name.casefold()
        if name not in names:
            continue
        owner = child = p
        while child.parent in processes:
            parent = processes[child.parent]
            if parent.created >= child.created:
                break
            parent_name = parent.name.casefold()
            if parent_name == name or (name in suite and parent_name == "3dmark.exe"):
                owner = parent
            child = parent
        groups.setdefault(owner, []).append(p)
    # Workloads launched by the 3DMark service can have no UI ancestor.
    hosts = [p for p in groups if p.name.casefold() == "3dmark.exe"]
    if len(hosts) == 1:
        host, = hosts
        for owner in tuple(groups):
            if owner != host and owner.name.casefold() in suite and owner.created >= host.created:
                groups[host].extend(groups.pop(owner))
    return groups
