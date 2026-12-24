import ctypes as c
from ctypes import wintypes as w
import math
import os
import re
import sys

if __name__ == "__main__" and sys.argv[1:] == ["--nvml-tuning"]:
    from nvml_tuning import worker
    sys.exit(worker())

import tempfile
from pathlib import Path
import subprocess
import time
import tkinter as tk
from tkinter import filedialog, font, messagebox, ttk

from dataclasses import replace
from functools import lru_cache
from overlay_layout import Placement, register_overlay_fonts
from studio_theme import PALETTE, rounded_rect
from sensor_sources import SensorSources
from frame_monitor import Capture, find_game_window, foreground, user32, window_bounds
from monitor_targets import monitor_targets, unique_names
from steam_games import discover_steam, steam_root
from monitor_options import METRICS, MonitorOptions, POWER_MODES, load_power_mode, save_power_mode
from nvidia_driver import DriverProfiles
from gpu_monitor import Graphics
from system_monitor import CpuUsage, physical_memory, private_working_set
from vf_driver import curve_tables
from studio_tray import ICON, MAIN_TITLE, StudioTray, first_instance
from game_surface import GameSurface, TextRun
from performance_log import PerformanceLog, hardware_readings, log_directory
from game_sessions import game_groups, process_snapshot


OSD_LABELS = {"fps":"Framerate", "low":"1% Low / 30s", "ms":"Frametime", "gpu":"GPU usage",
              "voltage":"GPU voltage",
              "temp":"GPU temperature", "power":"GPU power", "clock":"GPU core clock", "memclock":"GPU memory clock", "vram":"VRAM usage",
              "cpu":"CPU usage", "ram":"RAM usage", "game":"Game RAM"}
OSD_FRAME_UNITS = {"fps":"FPS","low":"FPS","ms":"ms"}
OSD_READING = re.compile(r"(~?[+-]?\d+(?:[.,]\d+)?(?:\s*/\s*[+-]?\d+(?:[.,]\d+)?)?)\s*([^\d\s].*)?")
OVERLAY_COLORS = {
    "bg": "#0D131A",
    "border": "#2A384B",
    "divider": "#223042",
    "fps_lbl": "#2DD4BF",
    "fps_val": "#F8FAFC",
    "low_lbl": "#5EEAD4",
    "gpu_lbl": "#F59E0B",
    "cpu_lbl": "#60A5FA",
    "ram_lbl": "#38BDF8",
    "game_lbl": "#A78BFA",
    "val": "#E2E8F0",
    "val_sub": "#CBD5E1",
    "unit": "#8B9CB3",
    "muted": "#64748B",
    "error": "#F87171",
}


class RoundedCard(tk.Frame):
    def __init__(self, parent, *, fill=PALETTE["surface"], border=PALETTE["border"],
                 outer_bg=PALETTE["bg"], body_style="Card.TFrame",
                 radius=8, padx=14, pady=12):
        super().__init__(parent, bg=outer_bg, bd=0, highlightthickness=0)
        self._fill = fill
        self._border = border
        self._radius = radius
        self._size = None
        self._canvas = tk.Canvas(self, bg=outer_bg, bd=0, highlightthickness=0)
        self._canvas.place(x=0, y=0, relwidth=1, relheight=1)
        self._shape = None
        self.body = ttk.Frame(self, style=body_style)
        self.body.pack(fill="both", expand=True, padx=padx, pady=pady)
        self._canvas.bind("<Configure>", self._redraw)

    def _redraw(self, event):
        size = (event.width, event.height)
        if size == self._size or event.width < 4 or event.height < 4:
            return
        self._size = size
        pts = rounded_rect(0.5, 0.5, event.width - 1.5, event.height - 1.5, self._radius)
        if self._shape is None:
            self._shape = self._canvas.create_polygon(
                pts, fill=self._fill, outline=self._border, width=1
            )
        else:
            self._canvas.coords(self._shape, *pts)


class Overlay:
    def __init__(self, root):
        self.window = root
        self.scale = root.winfo_fpixels("1i") / 96
        self.surface = None

    @property
    def hwnd(self):
        return self.surface.hwnd if self.surface else None

    def layout(self, shown, external, appearance):
        self.hide()
        labels = {key:OSD_LABELS[key] for key in OSD_LABELS if key in shown}
        labels.update(external)
        self.rows = {}
        self.runs = []
        self._items, self._cache = {}, {}
        self._value_width = self._unit_width = self._label_width = 0
        self._bounds = None
        self.width = self.height = 0
        self.gap = max(2,round(appearance.size*self.scale/2))
        faces = {}
        for key,title in labels.items():
            style = appearance.overrides.get(key,{})
            family = style.get("family",appearance.family)
            pixels = round(self.scale*style.get("size",appearance.size))
            signature = (family,pixels)
            if signature not in faces:
                face = font.Font(root=self.window,family=family,size=-pixels,weight="bold")
                faces[signature] = (lru_cache(maxsize=64)(face.measure), face.metrics("linespace"))
            measure, linespace = faces[signature]
            if key in ("fps","low","ms"):
                group = "fps_lbl"
            elif key=="cpu" or key.startswith("内置 CPU/"):
                group = "cpu_lbl"
            elif key in ("ram","game") or key in external and key not in METRICS:
                group = "game_lbl" if key=="game" else "ram_lbl"
            else:
                group = "gpu_lbl"
            ink = style.get("color",appearance.color)
            label = TextRun(0,0,title,family,pixels,ink or OVERLAY_COLORS[group],False)
            number = TextRun(0,0,"",family,pixels,ink or OVERLAY_COLORS["val"],True)
            unit = TextRun(0,0,"",family,pixels,ink or OVERLAY_COLORS["unit"],False)
            row_height = linespace+self.gap//2
            self.rows[key] = (label,number,unit,measure,row_height,title)
            self._items[key] = number
            self._label_width = max(self._label_width, min(measure(title),20*pixels))
            sample = "88.88 / 88.88" if key in ("ram","vram") else "8888.8"
            self._value_width = max(self._value_width,measure(sample))
            self._unit_width = max(self._unit_width,measure("MHz"))
        if self.rows:
            self._arrange(self.window.winfo_screenwidth(),self.window.winfo_screenheight())

    def _arrange(self, width, height):
        gap = self.gap
        label_width = min(self._label_width,max(0,width-self._value_width-self._unit_width-5*gap))
        table_width = label_width+self._value_width+self._unit_width+5*gap
        left = y = gap
        self.runs = []
        self._cells = {}
        bottom = used_width = 0
        for index,(key,(label,number,unit,measure,row_height,title)) in enumerate(self.rows.items()):
            if y>gap and y+row_height+gap>height:
                left += table_width
                y = gap
            if left>gap and left+table_width-gap>width:
                old_label = self.runs[-3]
                self._cells.popitem()
                self.runs[-3:] = [replace(old_label,text=f"另有 {len(self.rows)-index+1} 项")]
                break
            label.x = left
            number.x = left+label_width+2*gap+self._value_width
            unit.x = number.x+gap
            label.y = number.y = unit.y = y+row_height//2
            label.text = title
            if measure(title)>label_width:
                lo,hi = 0,len(title)
                while lo<hi:
                    mid = (lo+hi+1)//2
                    if measure(title[:mid]+"…")<=label_width:
                        lo = mid
                    else:
                        hi = mid-1
                label.text = title[:lo]+"…" if label_width>=measure("…") else ""
            self.runs.extend((label,number,unit))
            # Split the gap so clearing a shorter value also erases its old shadow.
            split = number.x + gap//2
            self._cells[key] = ((left+label_width+gap,y,split,y+row_height),
                                (split,y,unit.x+self._unit_width+gap,y+row_height))
            y += row_height
            bottom = max(bottom,y)
            used_width = unit.x+self._unit_width+gap
        self.width = min(width,used_width)
        self.height = min(height,bottom+gap)
        self._bounds = (width,height)

    def show(self, window, values, placement):
        dirty = []
        resized = self._bounds != (window.width,window.height)
        for key,(_,number,unit,measure,_,_) in self.rows.items():
            value = values[key]
            if self._cache.get(key)==value:
                continue
            self._cache[key] = value
            match = OSD_READING.fullmatch(value)
            digits, suffix = (match[1], match[2] or OSD_FRAME_UNITS.get(key,"")) if match else (value,"")
            if digits != number.text:
                number.text = digits
                width = measure(digits)
                if width > self._value_width:
                    self._value_width = width
                    resized = True
                elif not resized and key in self._cells:
                    dirty.append((self._cells[key][0], number))
            if suffix != unit.text:
                unit.text = suffix
                width = measure(suffix)
                if width > self._unit_width:
                    self._unit_width = width
                    resized = True
                elif not resized and key in self._cells:
                    dirty.append((self._cells[key][1], unit))
        if resized:
            self._arrange(window.width,window.height)
        size = min(window.width,self.width), min(window.height,self.height)
        origin = placement.position(0,0,(window.width,window.height),*size)
        geometry = (*origin,*size)
        surface = self.surface
        try:
            if surface is None or surface.parent != window.hwnd or surface.geometry != geometry:
                self.hide()
                self.surface = GameSurface(window.hwnd,geometry)
                self.surface.paint(self.runs)
                self.surface.reveal()
            elif resized:
                surface.paint(self.runs)
            elif dirty:
                surface.paint(self.runs,dirty)
        except OSError as exc:
            self.hide()
            # A game can close between frame sampling and presentation. Other errors are actionable.
            if exc.winerror != 1400 or window_bounds(window.hwnd, window.pid) is not None:
                raise

    def hide(self):
        if self.surface is not None:
            self.surface.close()
            self.surface = None


class OverlayMetrics:
    def __init__(self, read_voltage_mv, mode="low"):
        self.read_voltage_mv = read_voltage_mv
        self.mode = mode
        self.cpu_usage = CpuUsage()
        self.next_read = 0
        self.game_pid = None
        self.values = {}

    def read(self, now, pid, gpu, enabled):
        refresh = now >= self.next_read
        if refresh and "cpu" in enabled:
            try:
                logical = self.cpu_usage.read(now)
                self.values["cpu"] = "采样中" if logical is None else f"{sum(logical)/len(logical):.1f}%"
            except (OSError, ValueError) as exc:
                self.cpu_usage.previous = None
                self.values["cpu"] = f"读取失败：{exc}"
        if refresh and "ram" in enabled:
            used, capacity = physical_memory()
            self.values["ram"] = f"{used/2**30:.1f} / {capacity/2**30:.1f} GiB"
        if refresh and "vram" in enabled:
            try:
                used, capacity = gpu.memory()
                self.values["vram"] = f"{used/2**30:.2f} / {capacity/2**30:.2f} GiB"
            except RuntimeError as exc:
                self.values["vram"] = f"读取失败：{exc}"
        if refresh:
            if "voltage" in enabled:
                try:
                    self.values["voltage"] = f"{self.read_voltage_mv():g} mV"
                except (OSError, RuntimeError) as exc:
                    self.values["voltage"] = f"读取失败：{exc}"
            for key, read, unit in (("gpu", gpu.utilization, "%"), ("temp", gpu.temperature, " °C")):
                if key in enabled:
                    try:
                        self.values[key] = f"{read()}{unit}"
                    except RuntimeError as exc:
                        self.values[key] = f"读取失败：{exc}"
            if "power" in enabled:
                try:
                    if self.mode == "low":
                        self.values["power"] = f"~{gpu.estimate_watts():.0f} W"
                    else:
                        self.values["power"] = f"{gpu.precise.watts():.0f} W"
                except (OSError, RuntimeError) as exc:
                    self.values["power"] = f"读取失败：{exc}"
            self.next_read = now + 1
        core = refresh and "clock" in enabled
        memory = "memclock" in enabled and (refresh or "memclock" not in self.values)
        if core or memory:
            try:
                clocks = gpu.clocks()
            except RuntimeError as exc:
                if core:
                    self.values["clock"] = f"读取失败：{exc}"
                if memory:
                    self.values["memclock"] = f"读取失败：{exc}"
            else:
                for wanted, key, domain in ((core, "clock", 0), (memory, "memclock", 4)):
                    if wanted:
                        try:
                            self.values[key] = f"{Graphics.mhz(clocks, domain)} MHz"
                        except RuntimeError as exc:
                            self.values[key] = f"读取失败：{exc}"
        if "game" in enabled and pid is not None and (refresh or pid != self.game_pid):
            try:
                self.values["game"] = f"{private_working_set(pid)/2**20:.1f} MiB"
            except OSError as exc:
                self.values["game"] = f"读取失败：{exc}"
            self.game_pid = pid
        if pid is None:
            self.values.pop("game", None)
            self.game_pid = None
        return self.values


class Studio:
    def core_voltage_mv(self):
        return self.vf_device.core_voltage_mv()

    def __init__(self, root, cpu_trace=None):
        self.cpu_trace = cpu_trace
        self.performance = PerformanceLog(log_directory())
        self.last_log_tick = None
        self.log_enabled = tk.BooleanVar(root, value=False)
        self.log_status = tk.StringVar(root, value="未记录")
        self.root, self.drs = root, DriverProfiles()
        self.power_mode = load_power_mode()
        self.gpu = Graphics(self.drs)
        self.vf_device = self.gpu.device
        self.curve_editor = None
        root.title(MAIN_TITLE)
        root.configure(bg=PALETTE["bg"])
        self.scale = max(1.0, root.winfo_fpixels("1i") / 96.0)
        self._configure_styles(root)

        pad_outer = round(16 * self.scale)
        card_pad_x = round(14 * self.scale)
        card_pad_y = round(12 * self.scale)
        card_radius = round(8 * self.scale)
        init_wrap = round(500 * self.scale)

        shell = ttk.Frame(root, style="App.TFrame", padding=pad_outer)
        shell.pack(fill="both", expand=True)

        header = ttk.Frame(shell, style="App.TFrame")
        header.pack(fill="x", pady=(0, round(10 * self.scale)))
        side = round(27 * self.scale)
        mark = tk.Canvas(header, width=side, height=side, bg=PALETTE["bg"], highlightthickness=0)
        mark.pack(side="left", padx=(0, round(8*self.scale)))
        mark.create_polygon(rounded_rect(0, 0, side, side, round(6*self.scale)), fill=PALETTE["accent"])
        mark.create_line(*(n*side for n in (.16,.66,.33,.66,.49,.28,.62,.67,.72,.48,.86,.48)),
                         fill=PALETTE["bg"], width=round(2*self.scale), joinstyle="round")
        ttk.Label(header, text="Afterburner Studio", style="Title.TLabel").pack(side="left", anchor="w")

        book = ttk.Notebook(shell)
        book.pack(fill="both", expand=True, pady=(0, round(10 * self.scale)))
        game = ttk.Frame(book, style="Page.TFrame", padding=(0, round(10 * self.scale), 0, 0))
        tune = ttk.Frame(book, style="Page.TFrame", padding=(0, round(10 * self.scale), 0, 0))
        book.add(game, text=" 游戏与监控 ")
        book.add(tune, text=" 显卡调校 ")

        self.manual_targets = monitor_targets()
        self.steam_targets = ()
        self.targets = self.manual_targets
        self.exe = tk.StringVar(value=self.targets[0])
        self.limit, self.profile = tk.StringVar(), tk.StringVar()
        self.frames = tk.StringVar(value="监控未启动")
        self.hardware, self.status = tk.StringVar(), tk.StringVar(value="就绪")
        self.capture = None
        self.overlay_metrics = OverlayMetrics(self.core_voltage_mv, self.power_mode)
        self.placement = Placement.load()
        register_overlay_fonts()
        self.options = MonitorOptions.load()
        self.osd = tk.BooleanVar(value=self.options.show_overlay)
        self.overlay = Overlay(root)
        self.overlay_layout = None
        self.external_values = {}

        # Tab 1: Game profile & FPS cap card
        profile_card = RoundedCard(game, radius=card_radius, padx=card_pad_x, pady=card_pad_y)
        profile_card.pack(fill="x", pady=(0, round(10 * self.scale)))
        pbody = profile_card.body

        ttk.Label(pbody, text="游戏进程", style="CardTitle.TLabel").pack(anchor="w", pady=(0, round(6 * self.scale)))
        line = self.row(pbody, pady=(0, round(6 * self.scale)))
        self.selector = selector = ttk.Combobox(line, textvariable=self.exe, values=self.targets, width=24)
        selector.pack(side="left", fill="x", expand=True, padx=(0, round(6 * self.scale)))
        selector.bind("<<ComboboxSelected>>", lambda e: self.action(self.read_profile))
        selector.bind("<Return>", lambda e: self.action(self.add_selected))
        self.button(line, "添加 EXE", self.browse)
        self.button(line, "读取配置", self.add_selected)

        steam_line = self.row(pbody, pady=(0, round(6 * self.scale)))
        self.button(steam_line, "刷新 Steam 库", self.refresh_steam)
        self.steam_status = tk.StringVar()
        ttk.Label(steam_line, textvariable=self.steam_status, style="CardSub.TLabel").pack(side="left")

        profile_lbl = ttk.Label(pbody, textvariable=self.profile, style="CardSub.TLabel", wraplength=init_wrap)
        profile_lbl.pack(anchor="w", pady=(0, round(8 * self.scale)))

        self._divider(pbody, pady=(0, round(8 * self.scale)))

        line = self.row(pbody, pady=(0, round(4 * self.scale)))
        ttk.Label(line, text="帧率上限", style="Card.TLabel").pack(side="left")
        ttk.Entry(line, textvariable=self.limit, width=8).pack(side="left", padx=(round(8 * self.scale), round(4 * self.scale)))
        ttk.Label(line, text="FPS", style="CardSub.TLabel").pack(side="left", padx=(0, round(8 * self.scale)))
        self.button(line, "应用", lambda: self.write_profile(int(self.limit.get())))
        self.button(line, "恢复驱动默认", lambda: self.write_profile(None))

        cap_hint = ttk.Label(
            pbody,
            text="0 表示关闭限帧。应用后重新启动游戏，以加载驱动配置。",
            style="CardHint.TLabel",
            wraplength=init_wrap,
        )
        cap_hint.pack(anchor="w")
        self._bind_wrap(pbody, (profile_lbl, cap_hint))

        # Tab 1: Live monitoring & overlay card
        monitor_card = RoundedCard(game, radius=card_radius, padx=card_pad_x, pady=card_pad_y)
        monitor_card.pack(fill="both", expand=True)
        mbody = monitor_card.body

        line = self.row(mbody, pady=(0, round(8 * self.scale)))
        self.monitor_button = self.button(line, "开始监控", self.toggle_capture, accent=True)
        self._divider(mbody, pady=(0, round(8 * self.scale)))

        ttk.Label(mbody, textvariable=self.frames, style="MetricHero.TLabel").pack(anchor="w", pady=(0, round(4 * self.scale)))
        ttk.Label(mbody, textvariable=self.hardware, style="MetricMono.TLabel").pack(anchor="w", pady=(0, round(6 * self.scale)))
        osd_hint = ttk.Label(
            mbody,
            text="叠层跟随最近使用的游戏窗口。切换到其他软件时继续显示，游戏最小化时隐藏。",
            style="CardHint.TLabel",
            wraplength=init_wrap,
        )
        osd_hint.pack(anchor="w")
        self._bind_wrap(mbody, (osd_hint,))

        # Tab 2: Clock offsets & power limit card
        tune_card = RoundedCard(tune, radius=card_radius, padx=card_pad_x, pady=card_pad_y)
        tune_card.pack(fill="x", pady=(0, round(10 * self.scale)))
        tbody = tune_card.body

        ttk.Label(tbody, text="频率与功耗", style="CardTitle.TLabel").pack(anchor="w", pady=(0, round(6 * self.scale)))
        self.vf_readback = tk.StringVar()
        self.core_node = tk.StringVar()
        self.selected_core_uv = None
        self.confirmed_points = {}
        core_summary = ttk.Label(tbody, textvariable=self.vf_readback, style="Card.TLabel", wraplength=init_wrap)
        core_summary.pack(anchor="w", pady=(0, 2))
        node_label = ttk.Label(tbody, textvariable=self.core_node, style="CardSub.TLabel", wraplength=init_wrap)
        node_label.pack(anchor="w", pady=(0, 4))
        grid = ttk.Frame(tbody, style="Card.TFrame")
        grid.pack(fill="x")
        self.values = {}
        for row_idx, (key, label) in enumerate((("core", "P0 全局核心偏移 · MHz"), ("memory", "P0 显存偏移 · MHz"), ("power", "功耗上限 · W"))):
            ttk.Label(grid, text=label, style="Card.TLabel").grid(
                row=row_idx, column=0, sticky="w", pady=round(3 * self.scale)
            )
            value = self.values[key] = tk.StringVar()
            ttk.Entry(grid, textvariable=value, width=10).grid(
                row=row_idx, column=1, sticky="w", padx=(round(8 * self.scale), round(8 * self.scale)), pady=round(3 * self.scale)
            )
            btn = ttk.Button(grid, text="应用 P0 并读回" if key == "core" else "应用并读回",
                             command=lambda k=key: self.action(lambda: self.apply_tuning(k)))
            btn.grid(row=row_idx, column=2, sticky="w", pady=round(3 * self.scale))

        line = self.row(tbody, pady=(round(8 * self.scale), round(8 * self.scale)))
        self.button(line, "读取当前参数", self.read_tuning)
        self.button(line, "VF 曲线 / 自动扫描", self.open_curve)

        self._divider(tbody, pady=(0, round(8 * self.scale)))
        self.ranges = tk.StringVar()
        ranges_lbl = ttk.Label(tbody, textvariable=self.ranges, style="CardHint.TLabel", wraplength=init_wrap)
        ranges_lbl.pack(anchor="w")
        self._bind_wrap(tbody, (ranges_lbl, core_summary, node_label))

        # Tab 2: Fan control card
        fan_card = RoundedCard(tune, radius=card_radius, padx=card_pad_x, pady=card_pad_y)
        fan_card.pack(fill="x")
        fbody = fan_card.body

        ttk.Label(fbody, text="风扇控制", style="CardTitle.TLabel").pack(anchor="w", pady=(0, round(6 * self.scale)))
        line = self.row(fbody, pady=(0, 0))
        ttk.Label(line, text="风扇编号", style="Card.TLabel").pack(side="left")
        self.fan_id, self.fan_pct = tk.StringVar(value="0"), tk.StringVar()
        count = len(self.gpu.initial.fans)
        fans = ttk.Combobox(line, values=list(range(count)), textvariable=self.fan_id, state="readonly", width=4)
        fans.pack(side="left", padx=(round(6 * self.scale), round(10 * self.scale)))
        fans.bind("<<ComboboxSelected>>", lambda e: self.action(self.read_fan))
        ttk.Entry(line, textvariable=self.fan_pct, width=6).pack(side="left")
        ttk.Label(line, text="%", style="CardSub.TLabel").pack(side="left", padx=(round(4 * self.scale), round(10 * self.scale)))
        self.button(line, "固定转速", lambda: self.apply_fan(int(self.fan_pct.get())), accent=True)
        self.button(line, "恢复自动", lambda: self.apply_fan(None))

        self.settings_page = ttk.Frame(book, style="Page.TFrame", padding=(0, round(10 * self.scale), 0, 0))
        book.add(self.settings_page, text=" 监控与叠层 ")
        self.monitor_page = None
        self.external = SensorSources()
        if cpu_trace is not None:
            cpu = self.external.cpu
            cpu.options = replace(cpu.options, enabled=True, monitored=cpu.options.monitored | cpu.load_keys.keys())
            columns = ("monotonic", "pid", "fps", "package_temperature", "package_power", "total_cpu", *cpu.load_keys)
            cpu_trace.write(",".join(columns) + "\n")
        self.layout_overlay()
        self.settings_page.bind("<Map>", lambda _: self._show_settings(card_radius, card_pad_x, card_pad_y))
        self.profiles_tab = ttk.Frame(book, style="Page.TFrame", padding=(0, round(10 * self.scale), 0, 0))
        book.add(self.profiles_tab, text=" 档位与启动 ")
        self.profiles = None
        self.profiles_tab.bind("<Map>", lambda _: self.action(
            lambda: self._show_profiles(card_radius, card_pad_x, card_pad_y)))

        # Status footer
        footer = RoundedCard(
            shell,
            fill=PALETTE["recessed"],
            border=PALETTE["border"],
            body_style="Footer.TFrame",
            radius=round(6 * self.scale),
            padx=round(12 * self.scale),
            pady=round(7 * self.scale),
        )
        footer.pack(fill="x")
        ttk.Label(footer.body, text="状态", style="FooterTag.TLabel").pack(side="left", anchor="n", padx=(0, round(8 * self.scale)))
        status_lbl = ttk.Label(footer.body, textvariable=self.status, style="Footer.TLabel", wraplength=init_wrap)
        status_lbl.pack(side="left", fill="x", expand=True, anchor="w")
        self._bind_wrap(footer.body, (status_lbl,), reserve=round(46 * self.scale))

        self.exe.trace_add("write", self.target_changed)
        self.read_profile()
        self.action(lambda: self.read_tuning(snapshot=self.gpu.initial))
        self._fit_window()
        root.iconbitmap(default=str(ICON))
        self.tray = StudioTray(root, self.close)
        self.action(self.refresh_steam)
        self.action(self.start_capture)
        self.tick()

    def _show_settings(self, card_radius, card_pad_x, card_pad_y):
        if self.monitor_page is None:
            from monitor_page import MonitorPage

            card = RoundedCard(self.settings_page, radius=card_radius, padx=card_pad_x, pady=card_pad_y)
            card.pack(fill="both", expand=True)
            self.monitor_page = MonitorPage(self, card.body, OSD_LABELS)
        else:
            self.monitor_page.refresh()

    def _show_profiles(self, radius, padx, pady):
        if self.profiles is None:
            from gpu_profiles import load_slots
            from profile_manager import ProfileManager

            slots = load_slots()
            upper = RoundedCard(self.profiles_tab, radius=radius, padx=padx, pady=pady)
            upper.pack(fill="x", pady=(0, round(10 * self.scale)))
            lower = RoundedCard(self.profiles_tab, radius=radius, padx=padx, pady=pady)
            lower.pack(fill="x")
            self.profiles = ProfileManager(self, upper.body, lower.body, slots)
        elif not self.profiles.busy and self.profiles.startup is None:
            self.profiles.query_startup()

    def start_in_tray(self, args):
        from windows_startup import startup_slot

        number = startup_slot(args)
        if number is not None:
            if user32.GetAsyncKeyState(0x10) & 0x8000:  # VK_SHIFT
                self.status.set("已按住 Shift，本次登录跳过自动应用显卡档位")
            else:
                from profile_manager import apply_at_login

                apply_at_login(self, number)
        self.tray.hide()

    def _configure_styles(self, root):
        root.option_add("*TCombobox*Listbox.background", PALETTE["recessed"])
        root.option_add("*TCombobox*Listbox.foreground", PALETTE["text"])
        root.option_add("*TCombobox*Listbox.selectBackground", PALETTE["accent_bg"])
        root.option_add("*TCombobox*Listbox.selectForeground", PALETTE["accent_fg"])
        root.option_add("*TCombobox*Listbox.font", ("Microsoft YaHei UI", 10))

        style = ttk.Style(root)
        style.theme_use("clam")
        style.configure(".", font=("Microsoft YaHei UI", 10))

        style.configure("App.TFrame", background=PALETTE["bg"])
        style.configure("Page.TFrame", background=PALETTE["bg"])
        style.configure("Card.TFrame", background=PALETTE["surface"])
        style.configure("Footer.TFrame", background=PALETTE["recessed"])

        style.configure("Title.TLabel", background=PALETTE["bg"], foreground=PALETTE["text"], font=("Segoe UI Semibold", 17))
        style.configure("Card.TLabel", background=PALETTE["surface"], foreground=PALETTE["text"])
        style.configure("CardTitle.TLabel", background=PALETTE["surface"], foreground=PALETTE["text"], font=("Microsoft YaHei UI", 10, "bold"))
        style.configure("CardSub.TLabel", background=PALETTE["surface"], foreground=PALETTE["text_sub"])
        style.configure("CardHint.TLabel", background=PALETTE["surface"], foreground=PALETTE["text_muted"], font=("Microsoft YaHei UI", 9))
        style.configure("MetricHero.TLabel", background=PALETTE["surface"], foreground=PALETTE["accent"], font=("Microsoft YaHei UI", 13, "bold"))
        style.configure("MetricMono.TLabel", background=PALETTE["surface"], foreground=PALETTE["text_sub"], font=("Consolas", 10))
        style.configure("FooterTag.TLabel", background=PALETTE["recessed"], foreground=PALETTE["text_muted"], font=("Microsoft YaHei UI", 9, "bold"))
        style.configure("Footer.TLabel", background=PALETTE["recessed"], foreground=PALETTE["text_sub"], font=("Microsoft YaHei UI", 9))

        style.configure(
            "TNotebook",
            background=PALETTE["bg"],
            lightcolor=PALETTE["bg"], darkcolor=PALETTE["bg"], bordercolor=PALETTE["bg"],
            borderwidth=0,
            tabmargins=(0, 0, 0, 0),
        )
        style.configure(
            "TNotebook.Tab",
            background=PALETTE["recessed"],
            foreground=PALETTE["text_sub"],
            bordercolor=PALETTE["border"],
            lightcolor=PALETTE["border"],
            darkcolor=PALETTE["border"],
            focuscolor=PALETTE["accent"],
            padding=(round(14 * self.scale), round(6 * self.scale)),
            borderwidth=1,
        )
        style.map(
            "TNotebook.Tab",
            # clam's selected tab has a different padding and baseline.
            padding=[],
            background=[("selected", PALETTE["surface"]), ("active", PALETTE["hover"])],
            foreground=[("selected", PALETTE["accent"]), ("active", PALETTE["text"])],
            expand=[("selected", (0, 0, 0, 0))],
        )

        btn_pad = (round(11 * self.scale), round(5 * self.scale))
        style.configure(
            "TButton",
            background=PALETTE["hover"],
            foreground=PALETTE["text"],
            bordercolor=PALETTE["border"],
            lightcolor=PALETTE["border"],
            darkcolor=PALETTE["border"],
            focuscolor=PALETTE["accent"],
            padding=btn_pad,
            relief="flat",
            borderwidth=1,
        )
        style.map(
            "TButton",
            background=[("pressed", PALETTE["recessed"]), ("active", PALETTE["active"])],
            bordercolor=[("focus", PALETTE["accent"]), ("active", PALETTE["accent"])],
            lightcolor=[("focus", PALETTE["accent"]), ("active", PALETTE["accent"])],
            darkcolor=[("focus", PALETTE["accent"]), ("active", PALETTE["accent"])],
        )

        style.configure(
            "Accent.TButton",
            background=PALETTE["accent_bg"],
            foreground=PALETTE["accent_fg"],
            bordercolor=PALETTE["accent_bg"],
            lightcolor=PALETTE["accent_bg"],
            darkcolor=PALETTE["accent_bg"],
            focuscolor=PALETTE["text"],
            font=("Microsoft YaHei UI", 10, "bold"),
            padding=btn_pad,
            relief="flat",
            borderwidth=1,
        )
        style.map(
            "Accent.TButton",
            background=[("pressed", PALETTE["accent_press"]), ("active", PALETTE["accent_hover"])],
            bordercolor=[("focus", PALETTE["text"]), ("active", PALETTE["accent_hover"])],
            lightcolor=[("focus", PALETTE["text"]), ("active", PALETTE["accent_hover"])],
            darkcolor=[("focus", PALETTE["text"]), ("active", PALETTE["accent_hover"])],
        )

        entry_pad = (round(7 * self.scale), round(4 * self.scale))
        style.configure(
            "TEntry",
            fieldbackground=PALETTE["recessed"],
            foreground=PALETTE["text"],
            insertcolor=PALETTE["accent"],
            bordercolor=PALETTE["border"],
            lightcolor=PALETTE["border"],
            darkcolor=PALETTE["border"],
            selectbackground=PALETTE["entry_sel"],
            selectforeground=PALETTE["text"],
            padding=entry_pad,
        )
        style.map(
            "TEntry",
            bordercolor=[("focus", PALETTE["accent"])],
            lightcolor=[("focus", PALETTE["accent"])],
            darkcolor=[("focus", PALETTE["accent"])],
        )

        style.configure(
            "TCombobox",
            fieldbackground=PALETTE["recessed"],
            background=PALETTE["hover"],
            foreground=PALETTE["text"],
            arrowcolor=PALETTE["text_sub"],
            bordercolor=PALETTE["border"],
            lightcolor=PALETTE["border"],
            darkcolor=PALETTE["border"],
            selectbackground=PALETTE["entry_sel"],
            selectforeground=PALETTE["text"],
            padding=entry_pad,
        )
        style.map(
            "TCombobox",
            fieldbackground=[("readonly", PALETTE["recessed"])],
            foreground=[("readonly", PALETTE["text"])],
            bordercolor=[("focus", PALETTE["accent"])],
            lightcolor=[("focus", PALETTE["accent"])],
            darkcolor=[("focus", PALETTE["accent"])],
            arrowcolor=[("active", PALETTE["accent"]), ("focus", PALETTE["accent"])],
        )

        style.configure(
            "Card.TCheckbutton",
            background=PALETTE["surface"],
            foreground=PALETTE["text"],
            indicatorbackground=PALETTE["recessed"],
            indicatorforeground=PALETTE["accent"],
            focuscolor=PALETTE["accent"],
            padding=(round(4 * self.scale), round(3 * self.scale)),
        )
        style.map(
            "Card.TCheckbutton",
            background=[("active", PALETTE["surface"])],
            foreground=[("active", PALETTE["text"])],
            indicatorbackground=[("selected", PALETTE["recessed"]), ("active", PALETTE["hover"])],
            indicatorforeground=[("selected", PALETTE["accent"])],
        )

        # ttk tiles the centre of a nine-slice image. A 1 px tile costs one
        # Tk_RedrawImage call per destination pixel on every tab switch.
        radius = round(6 * self.scale)
        border = radius + 1
        width, height = 2 * border + 96, 2 * border + 32
        element_size = dict(width=2 * border + 1, height=2 * border + 1)
        self.skin_images = {}

        def skin(color, surround):
            key = color, surround
            if key not in self.skin_images:
                image = tk.PhotoImage(master=root, width=width, height=height)
                image.put(color, to=(0, 0, width, height))
                fill = bytes.fromhex(color[1:])
                outside = bytes.fromhex(surround[1:])
                for y in range(radius):
                    row = []
                    for x in range(radius):
                        coverage = min(1, max(0, radius + .5 - math.hypot(radius-x, radius-y)))
                        rgb = bytes(round(a+(b-a)*coverage) for a,b in zip(outside, fill))
                        row.append("#"+rgb.hex())
                    for top in (y, height-1-y):
                        image.put("{"+" ".join(row)+"}", to=(0, top))
                        image.put("{"+" ".join(reversed(row))+"}", to=(width-radius, top))
                self.skin_images[key] = image
            return self.skin_images[key]

        for name, normal, hover, pressed in (("TButton", "hover", "active", "entry_sel"),
                                              ("Accent.TButton", "accent_bg", "accent_hover", "accent_press")):
            element = name + ".rounded"
            surface = PALETTE["surface"]
            style.element_create(element, "image", skin(PALETTE[normal], surface),
                                 ("pressed", skin(PALETTE[pressed], surface)), ("active", skin(PALETTE[hover], surface)),
                                 border=border, padding=0, sticky="nswe", **element_size)
            style.layout(name, [(element, {"sticky":"nswe","children":[
                ("Button.focus", {"sticky":"nswe","children":[
                    ("Button.padding", {"sticky":"nswe","children":[("Button.label", {"sticky":"nswe"})]})]})]})])
            style.configure(name, width=0, anchor="center")
        bg = PALETTE["bg"]
        style.element_create("StudioTab", "image", skin(bg, bg),
                             ("selected", skin(PALETTE["entry_sel"], bg)), ("active", skin(PALETTE["hover"], bg)),
                             border=border, padding=0, sticky="nswe", **element_size)
        style.layout("TNotebook.Tab", [("StudioTab", {"sticky":"nswe","children":[
            ("Notebook.padding", {"sticky":"nswe","children":[("Notebook.label", {"sticky":"nswe"})]})]})])
        style.layout("TNotebook", [("Notebook.padding", {"sticky":"nswe"})])

    def _fit_window(self):
        self.root.update_idletasks()
        screen_w = self.root.winfo_screenwidth()
        screen_h = self.root.winfo_screenheight()
        req_w = max(self.root.winfo_reqwidth(), round(560 * self.scale))
        req_h = self.root.winfo_reqheight()
        win_w = min(req_w + round(16 * self.scale), max(360, screen_w - 48))
        win_h = min(req_h + round(14 * self.scale), max(360, screen_h - 80))
        self.root.geometry(f"{win_w}x{win_h}")
        self.root.minsize(min(req_w, win_w), min(req_h, win_h))

    def _divider(self, parent, pady=8):
        tk.Frame(parent, height=1, bg=PALETTE["divider"], bd=0, highlightthickness=0).pack(fill="x", pady=pady)

    def _bind_wrap(self, container, labels, reserve=0):
        min_w = round(220 * self.scale)
        last = [None]

        def on_resize(event):
            target = max(min_w, event.width - reserve - 4)
            if last[0] is None or abs(last[0] - target) > 4:
                last[0] = target
                for lbl in labels:
                    lbl.configure(wraplength=target)

        container.bind("<Configure>", on_resize)

    def row(self, parent, pady=4):
        frame = ttk.Frame(parent, style="Card.TFrame")
        frame.pack(fill="x", pady=pady)
        return frame

    def button(self, parent, title, callback, *, accent=False):
        style = "Accent.TButton" if accent else "TButton"
        button = ttk.Button(parent, text=title, style=style, command=lambda: self.action(callback))
        button.pack(side="left", padx=(0, round(6 * self.scale)))
        return button

    def action(self, fn):
        try:
            fn()
        except (ValueError, OSError, RuntimeError, subprocess.SubprocessError) as exc:
            self.status.set(str(exc))
            messagebox.showerror("Afterburner Studio", str(exc), parent=self.root)

    def target_changed(self, *_):
        self.profile.set("请读取所选进程的驱动配置")
        self.limit.set("")

    def browse(self):
        paths = filedialog.askopenfilenames(title="添加到监控列表", filetypes=[("Windows 程序", "*.exe")])
        if paths:
            names = tuple(Path(path).name for path in paths)
            self.add_targets(names)
            self.exe.set(names[0])
            self.read_profile()

    def add_selected(self):
        if self.exe.get().casefold() not in {n.casefold() for n in self.targets}:
            self.add_targets((self.exe.get(),))
        self.read_profile()

    def add_targets(self, names):
        self.manual_targets = monitor_targets(names)
        self.update_targets()

    def refresh_steam(self):
        self.steam_status.set("正在扫描 Steam 库…")
        try:
            root = steam_root()
            names = discover_steam(root) if root is not None else ()
        except (OSError, ValueError):
            self.steam_status.set("Steam 扫描失败")
            raise
        self.steam_targets = names
        self.update_targets()
        self.steam_status.set(f"自动识别 {len(names)} 个游戏进程" if root is not None else "未检测到 Steam")

    def update_targets(self):
        targets = unique_names((*self.manual_targets, *self.steam_targets))
        if {n.casefold() for n in targets} == {n.casefold() for n in self.targets}:
            return
        self.targets = targets
        self.selector.configure(values=targets)
        if self.exe.get().casefold() not in {n.casefold() for n in targets}:
            self.exe.set(targets[0])
            self.read_profile()
        if self.capture:
            self.stop_capture(keep_logs=True)
            try:
                self.start_capture()
            except (OSError, ValueError, RuntimeError):
                self.performance.close("帧采集重启失败")
                raise

    def read_profile(self):
        name, apps, fps = self.drs.read(self.exe.get())
        self.profile.set(f"驱动配置：{name}　关联程序：{apps}")
        self.limit.set(str(fps))

    def write_profile(self, fps):
        exe = self.exe.get()
        name, apps, _ = self.drs.read(exe)
        if apps > 1 and not messagebox.askyesno("共享驱动配置", f"{name} 关联了 {apps} 个程序。对整个配置应用？"):
            return
        self.drs.write(exe, fps)
        self.read_profile()
        self.status.set(f"{exe} 限帧配置已保存，并已从新驱动会话读回。")

    def read_fan(self):
        self.fan_pct.set(str(self.gpu.tune("read").fans[int(self.fan_id.get())]))

    def open_curve(self):
        if self.curve_editor is None:
            from vf_editor import CurveEditor

            self.curve_editor = CurveEditor(self, PALETTE)
        else:
            if self.curve_editor.window.state() == "withdrawn":
                self.curve_editor.reload()
            self.curve_editor.show()

    def read_tuning(self, points=None, snapshot=None):
        if snapshot is None:
            snapshot = self.gpu.tune("read")
        core = snapshot.core
        self.values["core"].set(str(core.offset))
        self.memory_tuning = snapshot.memory
        self.values["memory"].set(self.memory_tuning.text)
        if self.curve_editor is not None:
            self.curve_editor.display_memory(self.memory_tuning)
        watts = snapshot.watts
        self.values["power"].set(f"{watts:g}")
        lo, hi = snapshot.limits
        self.ranges.set(f"核心 {core.minimum} 至 {core.maximum:+d} MHz  ·  显存 {self.memory_tuning.limits}  ·  功耗 {lo:g}–{hi:g} W")
        self.fan_pct.set(str(snapshot.fans[int(self.fan_id.get())]))
        refresh_editor = points is None and self.curve_editor is not None and not self.curve_editor.dirty()
        if points is None:
            try:
                points = curve_tables(self.vf_device)[0]
            except (OSError,RuntimeError) as exc:
                self.vf_readback.set(f"VF 核心节点读取失败：{exc}")
                self.confirmed_points = {}
                self.core_node.set("")
                return
        self.confirmed_points = {p.uv: p for p in points}
        offsets = [p.delta/1000 for p in points]
        lo,hi = min(offsets),max(offsets)
        span = f"全部 {lo:+g} MHz" if lo==hi else f"{lo:+g} 至 {hi:+g} MHz"
        if any(offsets):
            self.vf_readback.set(f"当前核心偏移 · VF 曲线 {span}（{sum(d!=0 for d in offsets)}/{len(points)} 点有偏移）")
        else:
            self.vf_readback.set(f"当前核心偏移 · P0 {core.offset:+d} MHz，VF 各节点偏移均为 0 MHz")
        if refresh_editor:
            self.curve_editor.display_points(points)
        else:
            self.show_core_node(self.selected_core_uv)

    def show_core_node(self, uv):
        self.selected_core_uv = uv
        if uv not in self.confirmed_points:
            self.core_node.set("")
            return
        p = self.confirmed_points[uv]
        self.core_node.set(f"VF 选中节点 {uv/1000:g} mV · 已读回 {p.delta/1000:+g} MHz"
                           f" · 目标 {p.khz/1000:g} MHz")

    def apply_tuning(self, kind, value=None):
        editor = self.curve_editor
        if editor and editor.phase not in ("idle", "unavailable"):
            raise RuntimeError("请等待 OC Scanner 就绪后再应用调校参数")
        if kind == "core" and editor and editor.dirty():
            raise ValueError("请先在 VF 窗口应用或放弃核心曲线草稿")
        entered = self.values[kind].get() if value is None else value
        snapshot = self.gpu.tune(kind, entered)
        self.read_tuning(snapshot=snapshot)
        self.status.set("显卡参数已应用，驱动读回一致。")

    def apply_fan(self, val):
        index = int(self.fan_id.get())
        snapshot = self.gpu.tune("fan", val, index)
        self.fan_pct.set(str(snapshot.fans[index]))
        self.status.set("风扇策略已应用，驱动读回一致。")

    def change_power_mode(self, mode):
        save_power_mode(mode)
        self.power_mode = self.overlay_metrics.mode = mode
        for key, button in self.mode_buttons.items():
            button.configure(style="Accent.TButton" if key == mode else "TButton")
        if mode == "low":
            self.gpu.precise.close()
        self.status.set(f"GPU 功耗 · {POWER_MODES[mode]}，下次采样生效")

    def change_options(self):
        self.apply_options(replace(self.options, show_overlay=self.osd.get()))

    def apply_options(self, options):
        previous = self.options
        try:
            options.save()
            self.options = options
        finally:
            self.osd.set(self.options.show_overlay)
        monitored = options.monitored
        if "power" not in monitored and not self.log_enabled.get():
            self.gpu.precise.close()
        if monitored != previous.monitored and self.capture:
            self.overlay_metrics = OverlayMetrics(self.core_voltage_mv, self.power_mode)
            if ("low" in monitored) != ("low" in previous.monitored):
                self.capture.stats.enable_low(self.log_enabled.get() or "low" in monitored)
        self.layout_overlay()
        if self.monitor_page is not None:
            self.monitor_page.refresh()
        if not options.show_overlay:
            self.overlay.hide()

    def overlay_labels(self):
        labels = {key:OSD_LABELS[key] for key in METRICS if key in self.options.overlay}
        additional,_ = self.external.overlay_data()
        labels.update(additional)
        return labels

    def layout_overlay(self):
        labels, self.external_values = self.external.overlay_data()
        shown = self.options.overlay
        if self.placement.order:
            labels = self.placement.ordered({**{k:OSD_LABELS[k] for k in METRICS if k in shown}, **labels})
            shown = frozenset()
        layout = (shown,tuple(labels.items()),self.placement.family,self.placement.size,self.placement.color,self.placement.overrides)
        if layout != self.overlay_layout:
            self.overlay.layout(shown, labels,self.placement)
            self.overlay_layout = layout

    def toggle_capture(self):
        if self.capture:
            self.stop_capture()
        else:
            self.start_capture()

    def toggle_log(self):
        enabled = self.log_enabled.get()
        if enabled and not self.capture:
            try:
                self.start_capture()
            except (OSError, ValueError, RuntimeError):
                self.log_enabled.set(False)
                raise
        if self.capture:
            self.capture.stats.enable_low(enabled or "low" in self.options.monitored)
        if enabled:
            self.last_log_tick = time.monotonic()
            self.log_status.set("等待游戏启动")
        else:
            self.performance.close()
            self.log_status.set("已保存" if self.performance.last_file else "未记录")
            if "power" not in self.options.monitored:
                self.gpu.precise.close()

    def open_recording(self):
        last = self.performance.last_file
        path = filedialog.askopenfilename(parent=self.root,title="选择性能日志",
                initialdir=last.parent if last else self.performance.directory,initialfile=last.name if last else "",
                filetypes=[("性能日志","*.csv")])
        if path:
            from performance_view import show_recording

            show_recording(self.root,Path(path))

    def open_log_directory(self):
        self.performance.directory.mkdir(parents=True,exist_ok=True)
        os.startfile(self.performance.directory)

    def record_sample(self, now, pid):
        try:
            groups = game_groups(process_snapshot(), self.targets)
            self.performance.finish_missing(now, groups)
            if groups:
                values = self.overlay_metrics.read(now, pid, self.gpu, METRICS)
                hardware = hardware_readings(values, self.external.cpu)
            elif "power" not in self.options.monitored:
                self.gpu.precise.close()
            for owner, members in groups.items():
                candidates = members
                if owner.name.casefold() == "3dmark.exe":
                    workloads = [p for p in members if p.name.casefold() != "3dmark.exe"]
                    if workloads:
                        candidates = workloads
                frames = [(p, self.capture.stats.latest(now, p.pid, since=self.last_log_tick)) for p in candidates]
                source, frame = max(frames, key=lambda item: (item[1] is not None, item[0].pid == pid,
                                    item[1][1] if item[1] else 0, item[0].created))
                if source.pid == pid:
                    memory = values["game"]
                else:
                    try:
                        memory = f"{private_working_set(source.pid)/2**20:.1f} MiB"
                    except OSError as exc:
                        memory = f"读取失败：{exc}"
                self.performance.append(now, owner, source, frame, memory, hardware)
            self.last_log_tick = now
        except (OSError, ValueError, RuntimeError) as exc:
            self.log_enabled.set(False)
            self.capture.stats.enable_low("low" in self.options.monitored)
            self.log_status.set("记录失败")
            detail = str(exc)
            try:
                self.performance.close()
            except OSError as close_error:
                detail += f"\n关闭日志失败：{close_error}"
            messagebox.showerror("性能日志",detail,parent=self.root)
        else:
            text = "等待游戏启动" if not groups else "记录中 · " + "、".join(p.name for p in groups)
            if self.log_status.get()!=text:
                self.log_status.set(text)

    def start_capture(self):
        self.game_window = None
        self.capture = Capture(self.targets)
        self.capture.stats.enable_low(self.log_enabled.get() or "low" in self.options.monitored)
        self.overlay_metrics = OverlayMetrics(self.core_voltage_mv, self.power_mode)
        self.monitor_button.configure(text="停止监控", style="TButton")
        self.frames.set("等待列表中的游戏产生画面…")
        self.status.set(f"监控已开启 · {len(self.targets)} 个游戏进程")

    def stop_capture(self, keep_logs=False):
        capture, self.capture = self.capture, None
        if self.log_enabled.get():
            self.log_status.set("等待监控")
        self.monitor_button.configure(text="开始监控", style="Accent.TButton")
        self.overlay.hide()
        self.frames.set("监控已停止")
        self.hardware.set("")
        if self.monitor_page is not None:
            self.monitor_page.reset()
        try:
            if not keep_logs:
                self.performance.close("监控已停止")
        finally:
            capture.close()
            self.gpu.precise.close()
        self.status.set("监控已停止")

    def tick(self):
        self.tray.poll()
        now = time.monotonic()
        editor = self.curve_editor
        vf_visible = editor is not None and editor.window.winfo_ismapped()
        if vf_visible and not self.capture:
            editor.display_memory_clock(self.overlay_metrics.read(now,None,self.gpu,{"memclock"})["memclock"])
        settings_visible = self.monitor_page is not None and self.settings_page.winfo_ismapped()
        if (self.capture or settings_visible) and now >= self.external.next_poll:
            self.external.poll(now)
            self.layout_overlay()
            if settings_visible:
                self.monitor_page.refresh(poll=True)
        if self.capture:
            if self.capture.error:
                detail = self.capture.error
                self.stop_capture()
                self.status.set(detail)
                messagebox.showerror("采集失败 · 可使用管理员启动", detail, parent=self.root)
            else:
                front = foreground()
                sample = self.capture.stats.latest(now, front.pid) if front else None
                if sample:
                    window = front
                else:
                    previous = self.game_window
                    window = window_bounds(previous.hwnd, previous.pid) if previous else None
                    if window:
                        sample = self.capture.stats.latest(now, window.pid)
                    else:
                        sample = self.capture.stats.latest(now)
                        if sample:
                            window = find_game_window(sample[0])
                self.game_window = window
                enabled = self.options.monitored
                pid = window.pid if window else (sample[0] if sample else None)
                sensor_refresh = now >= self.overlay_metrics.next_read
                requested = enabled | {"memclock"} if vf_visible else enabled
                logging = self.log_enabled.get()
                if logging and sensor_refresh:
                    self.record_sample(now, pid)
                values = self.overlay_metrics.read(now, pid, self.gpu, requested).copy()
                if vf_visible:
                    editor.display_memory_clock(values["memclock"])
                if sample:
                    _, fps, ms, low, application = sample
                    summary = [application]
                    if "fps" in enabled:
                        values["fps"] = f"{fps:.1f}"
                        summary.append(values["fps"] + " FPS")
                    if "ms" in enabled:
                        values["ms"] = f"{ms:.2f}"
                        summary.append(values["ms"] + " ms")
                    if "low" in enabled:
                        values["low"] = "采样中" if low is None else f"{low:.1f}"
                    self.frames.set("   ".join(summary))
                else:
                    self.frames.set("等待目标游戏产生画面…")
                    if window:
                        values.update(dict.fromkeys(enabled & {"fps","ms","low"}, "—"))
                if self.cpu_trace is not None and sensor_refresh and sample:
                    cpu_rows = self.external.cpu.readings
                    if {"package.temp","package.power"} <= cpu_rows.keys() and "cpu" in values:
                        detail = (cpu_rows["package.temp"].value, cpu_rows["package.power"].value, values["cpu"],
                                  *(cpu_rows[k].value for k in self.external.cpu.load_keys))
                        self.cpu_trace.write(f"{now:.6f},{pid},{fps:.3f}," + ",".join(detail) + "\n")
                gpu_values = [values[k] for k in ("temp", "gpu", "power", "clock", "voltage") if k in enabled]
                self.hardware.set("GPU  " + "   ".join(gpu_values) if gpu_values else "")
                if settings_visible:
                    self.monitor_page.update_values(values)
                if window and self.options.show_overlay and (self.options.overlay or self.external_values):
                    values.update(self.external_values)
                    self.overlay.show(window, values, self.placement)
                else:
                    self.overlay.hide()
        self.root.after(200, self.tick)

    def close(self):
        if self.curve_editor and self.curve_editor.dirty():
            if not messagebox.askyesno("VF 曲线", "放弃未应用的曲线改动并退出？", parent=self.root):
                return
        if self.curve_editor and self.curve_editor.phase in ("running", "stopping"):
            if not messagebox.askyesno("OC Scanner", "驱动扫描尚未结束。退出独立版并让驱动继续处理？", parent=self.root):
                return
        try:
            if self.capture:
                self.stop_capture()
        finally:
            self.tray.remove_icon()
            self.external.cpu.close()
            self.gpu.precise.close()
            self.root.destroy()


if __name__ == "__main__":
    user32.SetProcessDPIAware()
    startup = sys.argv[1:2] == ["--startup"]
    if getattr(sys, "frozen", False) and not first_instance(startup):
        sys.exit(0)
    root = tk.Tk()
    # Finish measuring the DPI-scaled controls before Windows displays the first frame.
    root.withdraw()
    root.report_callback_exception = lambda cls, exc, tb: messagebox.showerror(
        "独立版运行失败", f"{cls.__name__}：{exc}", parent=root)
    trace = None
    if sys.argv[1:] == ["--record-cpu"]:
        trace = tempfile.NamedTemporaryFile(mode="w", encoding="utf8", buffering=1, delete=False,
                                            prefix=f"studio-cpu-{os.getpid()}-", suffix=".csv")
    try:
        studio = Studio(root, cpu_trace=trace)
    except (OSError, RuntimeError, ValueError, subprocess.SubprocessError) as exc:
        messagebox.showerror("独立版启动失败", str(exc), parent=root)
        raise
    root.update_idletasks()
    if startup:
        studio.action(lambda: studio.start_in_tray(sys.argv[1:]))
    if not studio.tray.active:
        root.deiconify()
    try:
        root.mainloop()
    finally:
        if trace is not None:
            trace.close()
