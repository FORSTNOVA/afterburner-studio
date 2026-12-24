import csv
import ctypes as c
from ctypes import wintypes as w
from collections import deque
from typing import NamedTuple
from pathlib import Path
import math
import heapq
import subprocess
import tempfile
import threading
import time
import uuid

from monitor_targets import unique_names


PRESENTMON = Path(__file__).resolve().parent / "vendor/PresentMon/PresentMon.exe"
user32 = c.WinDLL("user32", use_last_error=True)
user32.GetForegroundWindow.restype = w.HWND
user32.GetWindowThreadProcessId.argtypes = [w.HWND, c.POINTER(w.DWORD)]
user32.ClientToScreen.argtypes = [w.HWND, c.POINTER(w.POINT)]


user32.GetClientRect.argtypes = [w.HWND, c.POINTER(w.RECT)]
user32.IsWindowVisible.argtypes = user32.IsIconic.argtypes = [w.HWND]
enum_window = c.WINFUNCTYPE(w.BOOL, w.HWND, w.LPARAM)
user32.EnumWindows.argtypes = [enum_window, w.LPARAM]


class GameWindow(NamedTuple):
    pid: int
    x: int
    y: int
    width: int
    height: int
    hwnd: int


def foreground():
    return window_bounds(user32.GetForegroundWindow())


def window_bounds(hwnd, expected_pid=None):
    if not hwnd or not user32.IsWindowVisible(hwnd) or user32.IsIconic(hwnd):
        return None
    pid, origin = w.DWORD(), w.POINT()
    rect = w.RECT()
    if not user32.GetWindowThreadProcessId(hwnd, c.byref(pid)):
        if c.get_last_error() == 1400:  # Window closed between queries.
            return None
        raise c.WinError(c.get_last_error())
    if expected_pid is not None and pid.value != expected_pid:
        return None
    if not user32.GetClientRect(hwnd, c.byref(rect)) or not user32.ClientToScreen(hwnd, c.byref(origin)):
        if c.get_last_error() == 1400:
            return None
        raise c.WinError(c.get_last_error())
    if rect.right and rect.bottom:
        return GameWindow(pid.value, origin.x, origin.y, rect.right, rect.bottom, hwnd)
    return None


def find_game_window(pid):
    handles = []
    @enum_window
    def collect(hwnd, _):
        owner = w.DWORD()
        user32.GetWindowThreadProcessId(hwnd, c.byref(owner))
        if owner.value == pid:
            handles.append(hwnd)
        return True
    if not user32.EnumWindows(collect, 0):
        raise c.WinError(c.get_last_error())
    windows = (window_bounds(hwnd, pid) for hwnd in handles)
    return max((win for win in windows if win), key=lambda win: win.width * win.height, default=None)


class FrameWindow:
    def __init__(self, application):
        self.application = application
        self.second = deque()
        self.thirty = deque()
        self.last_seen = 0
        self.low = None
        self.next_low = None

    def append(self, stamp, ms, now, track_low):
        frame = (stamp, ms)
        self.second.append(frame)
        while self.second[0][0] < stamp - 1:
            self.second.popleft()
        if track_low:
            if not self.thirty:
                self.next_low = stamp + 30
            self.thirty.append(frame)
            while self.thirty[0][0] < stamp - 30:
                self.thirty.popleft()
        self.last_seen = now

    def low_fps(self):
        stamp = self.thirty[-1][0]
        if stamp >= self.next_low:
            count = math.ceil(len(self.thirty) / 100)
            slow = heapq.nlargest(count, (ms for _, ms in self.thirty))
            self.low = 1000 * len(slow) / sum(slow)
            self.next_low = stamp + 1
        return self.low


class FrameStats:
    """Keep separate short and long windows for each presenting swap chain."""

    def __init__(self):
        self.chains = {}
        self.lock = threading.Lock()
        self.track_low = True

    def enable_low(self, enabled):
        with self.lock:
            self.track_low = enabled
            if not enabled:
                for window in self.chains.values():
                    window.thirty.clear()
                    window.low = None

    def record(self, row, now):
        key = int(row["ProcessID"]), row["SwapChainAddress"]
        stamp, ms = float(row["TimeInSeconds"]), float(row["msBetweenPresents"])
        if not math.isfinite(ms) or ms < 0 or not math.isfinite(stamp):
            raise ValueError("PresentMon 返回无效帧时间")
        if ms == 0:  # first present has no previous interval
            return
        with self.lock:
            for old in [k for k, h in self.chains.items() if now - h.last_seen > 3]:
                del self.chains[old]
            if key not in self.chains:
                self.chains[key] = FrameWindow(row["Application"])
            self.chains[key].append(stamp, ms, now, self.track_low)

    def snapshot(self, now, pid=None):
        sample = self.latest(now, pid)
        return sample[:4] if sample else None

    def latest(self, now, pid=None, since=None):
        with self.lock:
            live = [(key, h) for key, h in self.chains.items()
                    if now - h.last_seen <= 2 and (pid is None or key[0] == pid)
                    and (since is None or h.last_seen > since)]
            if not live:
                return None
            key, window = max(live, key=lambda item: (len(item[1].second), item[1].last_seen))
            mean_ms = sum(ms for _, ms in window.second) / len(window.second)
            low = window.low_fps() if self.track_low and window.thirty else None
            return key[0], 1000 / mean_ms, mean_ms, low, window.application


class Capture:
    def __init__(self, exe):
        names = unique_names((exe,) if isinstance(exe, str) else exe)
        if not names:
            raise ValueError("监控列表为空")
        self.session = "AfterburnerStudio-" + uuid.uuid4().hex
        self.stats, self.error = FrameStats(), None
        self.stopping = False
        self.stderr = tempfile.TemporaryFile()
        # Count application presents, independently of DWM's disposition of each frame.
        filters = [arg for name in names for arg in ("--process_name", name)]
        args = [str(PRESENTMON), "--session_name", self.session, *filters,
                "--output_stdout", "--v1_metrics", "--no_console_stats",
                "--no_track_display", "--no_track_gpu", "--no_track_input"]
        try:
            self.process = subprocess.Popen(args, stdout=subprocess.PIPE, stderr=self.stderr,
                                            text=True, encoding="mbcs", creationflags=subprocess.CREATE_NO_WINDOW)
        except OSError:
            self.stderr.close()
            raise
        self.reader = threading.Thread(target=self._read, daemon=True)
        self.reader.start()

    def _read(self):
        try:
            reader = csv.DictReader(self.process.stdout)
            required = {"Application", "ProcessID", "SwapChainAddress", "TimeInSeconds", "msBetweenPresents"}
            if reader.fieldnames is not None and not required.issubset(reader.fieldnames):
                raise ValueError(f"无法识别 PresentMon CSV 表头：{reader.fieldnames}")
            for row in reader:
                self.stats.record(row, time.monotonic())
            code = self.process.wait()
            if not self.stopping:
                self.stderr.seek(0)
                detail = self.stderr.read().decode("mbcs", errors="replace").strip()
                self.error = f"PresentMon 已退出（{code}）。{detail}"
        except (OSError, UnicodeError, ValueError, csv.Error, KeyError, TypeError) as exc:
            self.error = f"读取帧事件失败：{exc}"
        finally:
            self.process.stdout.close()

    def close(self):
        self.stopping = True
        try:
            if self.process.poll() is None:
                # Stop only this instance's private ETW session.
                stop = subprocess.run([str(PRESENTMON), "--session_name", self.session,
                                       "--terminate_existing_session"], capture_output=True,
                                      timeout=6, creationflags=subprocess.CREATE_NO_WINDOW)
                if stop.returncode and self.process.poll() is None:
                    raise RuntimeError(stop.stderr.decode("mbcs", errors="replace"))
                self.process.wait(timeout=5)
        finally:
            if self.process.poll() is None:
                self.process.kill()
                self.process.wait()
            self.reader.join(timeout=2)
            self.stderr.close()
