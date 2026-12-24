"""NVAPI telemetry for the same PCI device used by the VF editor."""
import ctypes as c
from pathlib import Path
import subprocess
import sys

from nvidia_driver import PTR, U32
from nvml_tuning import request_tuning
from vf_driver import VfDevice


ROOT = Path(__file__).resolve().parent
POWER_EXE = ROOT / "StudioPower.exe" if getattr(sys, "frozen", False) else ROOT / "build-qa/power/StudioPower.exe"


class PowerReader:
    """The system NVML proxy keeps driver pages mapped until its process exits."""
    def __init__(self, board):
        self.board = board
        self.process = None

    def watts(self):
        if self.process is None:
            self.process = subprocess.Popen([POWER_EXE, self.board], stdin=subprocess.PIPE,
                                            stdout=subprocess.PIPE, creationflags=subprocess.CREATE_NO_WINDOW)
        p = self.process
        p.stdin.write(b"P")
        p.stdin.flush()
        reply = p.stdout.readline().strip()
        if not reply.isdigit():
            raise RuntimeError(f"NVML 功耗进程返回异常 {reply!r}")
        return int(reply) / 1000

    def close(self):
        if self.process is not None:
            p, self.process = self.process, None
            with p:
                p.stdin.close()
                try:
                    code = p.wait(timeout=3)
                except subprocess.TimeoutExpired:
                    p.kill()
                    raise
                if code:
                    raise RuntimeError(f"NVML 功耗进程退出异常 ({code}) {p.stdout.read()!r}")


class Graphics:
    def __init__(self, api):
        self.initial = request_tuning("identify", None)
        self.board = self.initial.pci.bus_id.decode()
        self.precise = PowerReader(self.board)
        self.device = VfDevice(api, self)
        self.thermal = api.bind(0xE3640A56, PTR, U32, PTR)

    def pci_info(self):
        return self.initial.pci

    def tune(self, command, value=None, index=None):
        return request_tuning(command, self.board, value, index)

    def utilization(self):
        # NV_GPU_DYNAMIC_PSTATES_INFO_EX, domain 0 is graphics.
        data = (U32 * 18)((1 << 16) | 72)
        self.device.call(0x60DED2ED, "读取 GPU 占用", data)
        if not data[2] & 1:
            raise RuntimeError("NVAPI 未提供核心占用")
        return data[3]

    def temperature(self):
        data = (c.c_int32 * 17)((2 << 16) | 68)
        self.device.api.check(self.thermal(self.device.handle, 0, data), "读取 GPU 温度")
        if not data[1] or data[6] != 1:
            raise RuntimeError("NVAPI 未提供核心温度")
        return data[5]

    def clocks(self):
        # NV_GPU_CLOCK_FREQUENCIES_V3, CURRENT_FREQ, domains 0 and 4 in kHz.
        data = (U32 * 66)((3 << 16) | 264)
        self.device.call(0xDCB616C3, "读取 GPU 频率", data)
        return data

    @staticmethod
    def mhz(data, domain):
        if not data[2 + 2 * domain] & 1:
            raise RuntimeError(f"NVAPI 未提供频率域 {domain}")
        return data[3 + 2 * domain] // 1000

    def memory(self):
        # NV_GPU_MEMORY_INFO_EX_V1. Subtract free from allocatable, excluding reserved VRAM.
        data = (c.c_uint64 * 10)((1 << 16) | 80)
        self.device.call(0xC0599498, "读取整卡显存", data)
        if not 0 <= data[5] <= data[2] <= data[1] or not data[1]:
            raise RuntimeError("NVAPI 显存容量或可用量无效")
        return data[2] - data[5], data[1]

    def estimate_watts(self):
        # Private ClientPowerTopologyGetStatus v1. Channel 0 is in 1/100000 of default TGP.
        data = (U32 * 18)((1 << 16) | 72)
        self.device.call(0xEDCF624E, "读取 NVAPI 整卡功耗比例", data)
        if not data[1] or data[2] != 0 or not self.initial.default_mw:
            raise RuntimeError("驱动未提供整卡功耗比例或默认 TGP")
        return data[4] * self.initial.default_mw / 100_000_000
