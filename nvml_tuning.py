"""Short-lived NVML transactions. No tuning DLL is loaded in the UI process."""
import ctypes as c
from dataclasses import asdict, dataclass
import json
import os
from pathlib import Path
import subprocess
import sys

from nvidia_driver import ClockOffset, GPU, MemoryOffset, Pci

PROFILE_COMMANDS = ("profile-read", "profile-check", "profile-apply")


@dataclass(frozen=True)
class Tuning:
    pci: Pci
    core: ClockOffset
    memory: MemoryOffset
    watts: float
    limits: tuple
    fans: tuple
    default_mw: int


def transaction(command, board, value, index):
    gpu = GPU()
    try:
        pci = gpu.pci_info()
        if command != "identify" and board != pci.bus_id.decode():
            raise RuntimeError("显卡 PCI 地址已变化，请重新启动程序")
        if command in PROFILE_COMMANDS:
            from gpu_profiles import Settings, apply_settings, preflight, snapshot
            from nvidia_driver import DriverProfiles
            from vf_driver import VfDevice

            device = VfDevice(DriverProfiles(), gpu)
            if command == "profile-read":
                return asdict(snapshot(gpu, device))
            target = Settings.parse(value)
            if command == "profile-check":
                live = snapshot(gpu, device)
                preflight(gpu, device, live, target)
                return asdict(live)
            return asdict(apply_settings(gpu, device, target))
        if command == "memory":
            gpu.set_memory_offset(value)
        elif command in ("core", "power"):
            gpu.set_value(command, int(value))
        elif command == "fan":
            gpu.fan(index, value)
        elif command not in ("read", "identify"):
            raise ValueError(f"无效的显卡操作 {command}")
        return dict(pci=bytes(pci).hex(), core=bytes(gpu.clock(0)).hex(),
                    memory=bytes(gpu.clock(2)).hex(), limits=gpu.power_range(),
                    watts=gpu.scalar("nvmlDeviceGetPowerManagementLimit") / 1000,
                    default_mw=gpu.scalar("nvmlDeviceGetPowerManagementDefaultLimit"),
                    fans=[gpu.scalar("nvmlDeviceGetFanSpeed_v2", i)
                          for i in range(gpu.scalar("nvmlDeviceGetNumFans"))])
    finally:
        gpu.call("nvmlShutdown")


def worker():
    # Windowed PyInstaller has no sys.stdin/stdout. Use the inherited anonymous pipes.
    import msvcrt
    handle = c.windll.kernel32.GetStdHandle
    handle.restype = c.c_void_p
    inp = msvcrt.open_osfhandle(handle(-10), os.O_RDONLY | os.O_BINARY)
    out = msvcrt.open_osfhandle(handle(-11), os.O_WRONLY | os.O_BINARY)
    with os.fdopen(inp, "rb") as request, os.fdopen(out, "wb") as reply:
        try:
            data = transaction(**json.load(request))
        except (OSError, RuntimeError, ValueError, AttributeError, TypeError) as exc:
            reply.write(f"{type(exc).__name__}: {exc}".encode("utf8"))
            return 1
        reply.write(json.dumps(data).encode("utf8"))
    return 0


def request_tuning(command, board, value=None, index=None):
    args = [sys.executable]
    if not getattr(sys, "frozen", False):
        args.append(str(Path(__file__).resolve()))
    args.append("--nvml-tuning")
    req = dict(command=command, board=board, value=value, index=index)
    result = subprocess.run(args, input=json.dumps(req).encode(), capture_output=True,
                            creationflags=subprocess.CREATE_NO_WINDOW, timeout=10)
    if result.returncode:
        raise RuntimeError(f"NVML {command} 失败 ({result.returncode}) "
                           f"{result.stdout.decode('utf8')} {result.stderr.decode('utf8', errors='replace')}")
    data = json.loads(result.stdout)
    if command in PROFILE_COMMANDS:
        from gpu_profiles import Settings
        return Settings.parse(data)
    pci = Pci.from_buffer_copy(bytes.fromhex(data["pci"]))
    core = ClockOffset.from_buffer_copy(bytes.fromhex(data["core"]))
    memory = MemoryOffset.from_nvml(ClockOffset.from_buffer_copy(bytes.fromhex(data["memory"])), pci)
    return Tuning(pci, core, memory, data["watts"], tuple(data["limits"]), tuple(data["fans"]), data["default_mw"])


if __name__ == "__main__" and sys.argv[1:] == ["--nvml-tuning"]:
    sys.exit(worker())
