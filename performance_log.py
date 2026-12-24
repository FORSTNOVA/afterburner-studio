"""One row per hardware sample, one CSV per monitored game session."""
import csv
from datetime import datetime
import os
from pathlib import Path
import time

from exe_name import validate_exe


FPS = "帧率 (FPS)"
FRAME_MS = "平均帧时间 (ms)"
LOW = "30秒 1% Low (FPS)"
CPU_CLOCK = "CPU 最高核心频率 (MHz)"
GPU_VOLTAGE = "GPU 核心电压 (mV)"
SENSORS = {
    "cpu": ("整机 CPU 占用 (%)", "%"),
    "gpu": ("GPU 占用 (%)", "%"),
    "temp": ("GPU 温度 (°C)", "°C"),
    "power": ("GPU 功耗 (W)", "W"),
    "voltage": (GPU_VOLTAGE, "mV"),
    "clock": ("GPU 核心频率 (MHz)", "MHz"),
    "memclock": ("显存频率 (MHz)", "MHz"),
    "game": ("游戏私有工作集 (MiB)", "MiB"),
}
MEMORY = {"ram": ("系统已用内存 (GiB)", "系统总内存 (GiB)"),
          "vram": ("整卡已用显存 (GiB)", "整卡总显存 (GiB)")}
PACKAGE = {"package.temp": ("CPU 封装温度 (°C)", "°C"), "package.power": ("CPU 封装功耗 (W)", "W")}
METRICS = (FPS, FRAME_MS, LOW, CPU_CLOCK, *(v[0] for v in PACKAGE.values()),
           *(v[0] for v in SENSORS.values()), *(name for pair in MEMORY.values() for name in pair))
PREVIOUS_HEADERS = ("本地时间", "经过秒数", "游戏进程", "PID", *METRICS, "采样状态")
HEADERS = ("本地时间", "经过秒数", "游戏进程", "PID", "采样进程", "采样 PID", *METRICS, "采样状态")


def log_directory():
    return Path(os.environ["LOCALAPPDATA"]) / "AfterburnerStudio" / "Logs"


def hardware_readings(values, cpu):
    row = {}
    notes = []
    try:
        row[CPU_CLOCK] = cpu.peak_clock_mhz()
    except (OSError, ValueError) as exc:
        notes.append(f"CPU 频率：{exc}")

    def number(column, raw, unit):
        if raw.endswith(unit):
            row[column] = float(raw.removesuffix(unit).strip())
        else:
            notes.append(f"{column}：{raw}")

    for key,(column,unit) in SENSORS.items():
        if key != "game":
            raw = values[key]
            if key == "power" and raw.startswith("~"):
                notes.append("GPU 功耗为 NVAPI 估算值")
                raw = raw[1:]
            number(column,raw,unit)
    for key,(used,total) in MEMORY.items():
        raw = values[key]
        if raw.endswith(" GiB"):
            a,b = raw.removesuffix(" GiB").split(" / ")
            row[used],row[total] = float(a),float(b)
        else:
            notes.append(f"{used}：{raw}")
    for key,(column,unit) in PACKAGE.items():
        if cpu.options.enabled and key in cpu.options.monitored and key in cpu.readings:
            number(column,cpu.readings[key].value,unit)
        else:
            notes.append(f"{column}：未采集")
    return row, notes


class SessionFile:
    def __init__(self, directory, owner, now, stamp):
        validate_exe(owner.name)
        folder = directory / owner.name
        folder.mkdir(parents=True, exist_ok=True)
        self.path = folder / f"{stamp:%Y-%m-%d_%H-%M-%S-%f}_{owner.pid}.csv"
        self.owner = owner
        self.start = now
        self.stream = self.path.open("x", encoding="utf-8-sig", newline="")
        self.writer = csv.DictWriter(self.stream, fieldnames=HEADERS)

    def write(self, now, stamp, row):
        row.update(本地时间=stamp.isoformat(timespec="milliseconds"), 经过秒数=round(now-self.start,3),
                   游戏进程=self.owner.name, PID=self.owner.pid)
        self.writer.writerow(row)
        self.stream.flush()

    def finish(self, now, reason):
        try:
            self.write(now, datetime.now().astimezone(), {"采样状态":reason})
        finally:
            self.stream.close()


class PerformanceLog:
    def __init__(self, directory):
        self.directory = Path(directory)
        self.sessions = {}
        self.last_file = None

    def finish_missing(self, now, groups):
        for owner in self.sessions.keys() - groups.keys():
            self.sessions.pop(owner).finish(now, "游戏进程已退出")

    def append(self, now, owner, source, frame, memory, hardware):
        stamp = datetime.now().astimezone()
        sensors, errors = hardware
        row, notes = sensors.copy(), errors.copy()
        if owner not in self.sessions:
            session = self.sessions[owner] = SessionFile(self.directory, owner, now, stamp)
            self.last_file = session.path
            session.writer.writeheader()
            launched = datetime.fromtimestamp(owner.created / 10_000_000 - 11644473600).astimezone()
            notes.append(f"开始记录 · 游戏启动于 {launched:%Y-%m-%d %H:%M:%S}")
        row.update({"采样进程":source.name, "采样 PID":source.pid})
        if frame is None:
            notes.append("本次采样无新帧")
        else:
            _, fps, ms, low, _ = frame
            row.update({FPS:round(fps,3), FRAME_MS:round(ms,3)})
            if low is None:
                notes.append("1% Low 等待 30 秒窗口")
            else:
                row[LOW] = round(low,3)
        if memory.endswith(" MiB"):
            row[SENSORS["game"][0]] = float(memory.removesuffix(" MiB"))
        else:
            notes.append(f"游戏内存：{memory}")
        row["采样状态"] = "；".join(notes)
        self.sessions[owner].write(now, stamp, row)

    def close(self, reason="记录已停止"):
        errors = []
        while self.sessions:
            _, session = self.sessions.popitem()
            try:
                session.finish(time.monotonic(), reason)
            except OSError as exc:
                errors.append(f"{session.path}：{exc}")
        if errors:
            raise OSError("\n".join(errors))
