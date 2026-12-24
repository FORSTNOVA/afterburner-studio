import math
from pathlib import Path
from queue import Empty
import tkinter as tk
from tkinter import filedialog, messagebox, simpledialog, ttk

from vf_driver import Scanner, apply_curve, curve_tables, restore_scan_curve, restore_zero_curve, validate_delta
from ini_store import Ini
from studio import AB, decode_vf_curve


def profile_offsets(path, slot, points):
    raw = Ini(path).get(f"Profile{slot}", "VFCurve")
    if not raw:
        raise ValueError(f"档位 {slot} 没有保存 VF 曲线")
    saved = decode_vf_curve(raw)["points"]
    if [round(p["voltage"]*1000) for p in saved] != [p.uv for p in points]:
        raise ValueError("档位电压节点与当前显卡不一致，无法导入")
    return [round(p["offset"]*1000) for p in saved]


def scan_result_text(flags, graphics, memory, stable):
    if flags & 4 and not flags & (8 | 16):
        return (f"扫描完成 · 平均核心偏移 {graphics:+d} MHz · 显存 {memory:+d} MHz · "
                + ("驱动判定稳定" if stable else "驱动未确认稳定"))
    reasons = [(128, "GPU 忙"), (256, "检测到用户输入"), (64, "用户要求停止"),
               (512, "切换至电池"), (1024, "驱动服务挂起"), (2048, "驱动服务停止"),
               (4096, "后台扫描已禁用"), (8192, "配置不受支持"), (16, "驱动内部错误")]
    detail = "、".join(text for bit,text in reasons if flags & bit)
    if flags & (8 | 16):
        return f"扫描未完成 · {detail or '驱动已取消'}（0x{flags:X}）"
    if flags & 32:
        return "驱动暂无扫描结果"
    if flags == 2:
        return "驱动空闲"
    return f"驱动扫描状态 0x{flags:X}"


class CurveEditor:
    def __init__(self, studio, palette):
        self.studio = studio
        self.device = studio.vf_device
        self.colors = palette
        self.points, _ = curve_tables(self.device)
        self.offsets = [p.delta for p in self.points]
        self.selected = len(self.points)//2
        self.phase = "sync"
        self.scanner = None
        self.saved_scan = ()
        self.requesting_result = False
        self.timer = None
        self.drag = False
        self.window = win = tk.Toplevel(studio.root)
        win.withdraw()
        win.title("VF 曲线与 OC Scanner")
        win.configure(bg=palette["bg"])
        win.transient(studio.root)
        win.protocol("WM_DELETE_WINDOW", self.hide)
        outer = ttk.Frame(win, style="App.TFrame", padding=14)
        outer.pack(expand=True, fill="both")
        self.status = tk.StringVar(value="正在读取驱动扫描状态…")
        self.detail = tk.StringVar()
        self.preview = tk.BooleanVar(value=True)
        self.value = tk.StringVar()
        self.shift = tk.StringVar(value="15")
        self.memory = tk.StringVar()
        header = ttk.Frame(outer, style="App.TFrame")
        header.pack(fill="x")
        ttk.Label(header, text="核心电压 / 频率曲线", style="Title.TLabel").pack(side="left")
        ttk.Checkbutton(header, text="显示基准线", variable=self.preview, command=self.draw,
                        style="Card.TCheckbutton").pack(side="right")
        self.chart = tk.Canvas(outer, bg=palette["recessed"], width=680, height=320,
                               highlightthickness=0, takefocus=True)
        self.chart.pack(expand=True, fill="both", pady=8)
        self.chart.bind("<Configure>", lambda _e: self.draw())
        self.chart.bind("<ButtonPress-1>", self.press)
        self.chart.bind("<B1-Motion>", self.move)
        self.chart.bind("<ButtonRelease-1>", lambda _e: setattr(self, "drag", False))
        self.chart.bind("<Left>", lambda _e: self.select(max(0, self.selected-1)))
        self.chart.bind("<Right>", lambda _e: self.select(min(len(self.points)-1, self.selected+1)))
        ttk.Label(outer, textvariable=self.detail, style="CardSub.TLabel").pack(fill="x")

        point_row = self.row(outer)
        ttk.Label(point_row, text="目标 MHz", style="Card.TLabel").pack(side="left")
        self.target = ttk.Entry(point_row, width=7, textvariable=self.value)
        self.target.pack(side="left", padx=5)
        self.target.bind("<Return>", lambda _e: self.invoke(self.set_target))
        self.edit_buttons = [self.button(point_row,"设置此点",self.set_target),
                             self.button(point_row,"向右拉平",self.flatten)]
        self.shift_entry = ttk.Entry(point_row, width=6, textvariable=self.shift)
        self.shift_entry.pack(side="left", padx=(12,5))
        self.edit_buttons.append(self.button(point_row,"整线平移 MHz",self.shift_all))
        memory_row = self.row(outer)
        ttk.Label(memory_row,text="P0 显存偏移 · MHz",style="Card.TLabel").pack(side="left")
        self.memory_entry = ttk.Entry(memory_row,width=7,textvariable=self.memory)
        self.memory_entry.pack(side="left",padx=5)
        self.edit_buttons.append(self.button(memory_row,"应用显存偏移并读回",self.apply_memory))
        self.memory_detail = tk.StringVar()
        self.memory_clock = "采样中"
        ttk.Label(memory_row,textvariable=self.memory_detail,style="CardSub.TLabel").pack(side="left",padx=5)
        self.memory_range = tk.StringVar()
        ttk.Label(outer,textvariable=self.memory_range,style="CardSub.TLabel").pack(fill="x")
        actions = self.row(outer)
        self.reload_button = self.button(actions,"重新读取",self.reload)
        self.edit_buttons.append(self.button(actions,"导入小飞机档位",self.import_slot))
        self.apply_button = self.button(actions,"应用并读回",self.apply)
        scans = self.row(outer)
        self.start_button = self.button(scans,"自动扫描",self.start)
        self.stop_button = self.button(scans,"停止扫描",self.stop)
        self.result_button = self.button(scans,"读取扫描曲线",self.read_scan)
        self.restore_button = self.button(scans,"恢复扫描曲线",self.restore_scan)
        self.edit_buttons.append(self.button(scans,"恢复零偏移曲线",self.restore_zero))
        ttk.Label(outer, textvariable=self.status, style="Footer.TLabel").pack(fill="x", pady=(6,0))
        try:
            self.scanner = Scanner(self.device)
        except (OSError, RuntimeError) as exc:
            self.phase = "unavailable"
            self.status.set(str(exc))
        self.studio.read_tuning(self.points)
        self.display_memory(studio.memory_tuning)
        self.select(self.selected)
        self.show()

    def row(self, parent):
        row = ttk.Frame(parent, style="Card.TFrame", padding=4)
        row.pack(fill="x", pady=(4,0))
        return row

    def button(self, parent, text, fn):
        button = ttk.Button(parent, text=text, command=lambda: self.invoke(fn))
        button.pack(side="left", padx=3)
        return button

    def invoke(self, fn):
        try:
            fn()
        except (ValueError, RuntimeError, OSError) as exc:
            self.status.set(str(exc))
            messagebox.showerror("VF 曲线", str(exc), parent=self.window)

    def show(self):
        self.window.deiconify()
        self.window.lift()
        self.sync_controls()
        if self.scanner and self.timer is None:
            self.poll()

    def hide(self):
        if self.dirty() and not messagebox.askyesno("VF 曲线","放弃未应用的曲线改动？",parent=self.window):
            return
        self.offsets = [p.delta for p in self.points]
        self.select(self.selected)
        self.window.withdraw()
        if self.timer is not None and self.phase in ("idle","unavailable"):
            self.window.after_cancel(self.timer)
            self.timer = None

    def dirty(self):
        return any(p.delta != d for p,d in zip(self.points,self.offsets))

    def sync_controls(self):
        editable = self.phase in ("idle","unavailable")
        for w in [*self.edit_buttons, self.target, self.shift_entry, self.memory_entry]:
            w.state(["!disabled" if editable else "disabled"])
        self.apply_button.state(["!disabled" if editable and self.dirty() else "disabled"])
        self.start_button.state(["!disabled" if self.phase == "idle" and not self.dirty() else "disabled"])
        self.stop_button.state(["!disabled" if self.phase == "running" else "disabled"])
        self.result_button.state(["!disabled" if self.phase == "idle" and not self.dirty() else "disabled"])
        self.restore_button.state(["!disabled" if self.phase == "idle" and self.saved_scan else "disabled"])

    def select(self, i):
        self.selected = i
        p = self.points[i]
        self.studio.show_core_node(p.uv)
        offset_label = "草稿偏移" if self.offsets[i] != p.delta else "偏移"
        self.value.set(f"{(p.base+self.offsets[i])/1000:g}")
        self.detail.set(f"#{i+1}/{len(self.points)}    {p.uv/1000:g} mV    基准 {p.base/1000:g} MHz"
                        f"    {offset_label} {self.offsets[i]/1000:+g} MHz    目标 {self.value.get()} MHz")
        self.draw()
        self.sync_controls()

    def draw(self):
        chart = self.chart
        chart.delete("all")
        left, top, right, bottom = 68, 34, chart.winfo_width()-30, chart.winfo_height()-46
        if right <= left or bottom <= top:
            return
        targets = [(p.base+d)/1000 for p,d in zip(self.points,self.offsets)]
        bases = [p.base/1000 for p in self.points]
        # Keep axes still under the pointer while dragging.
        if not self.drag:
            values = targets + (bases if self.preview.get() else [])
            self.ymin = math.floor((min(values)-50)/250)*250
            self.ymax = math.ceil((max(values)+50)/250)*250
        lo, hi = self.points[0].uv, self.points[-1].uv
        def x(uv): return left+(uv-lo)*(right-left)/(hi-lo)
        def y(mhz): return bottom-(mhz-self.ymin)*(bottom-top)/(self.ymax-self.ymin)
        self.plot = left,top,right,bottom
        c = self.colors
        for i in range(6):
            yy = self.ymin + (self.ymax-self.ymin)*i/5
            chart.create_line(left,y(yy),right,y(yy),fill=c["divider"])
            chart.create_text(left-5,y(yy),text=f"{yy:.0f}",anchor="e",fill=c["text_sub"])
        for uv in range(math.ceil(lo/100000)*100000,hi+1,100000):
            chart.create_line(x(uv),top,x(uv),bottom,fill=c["divider"])
            chart.create_text(x(uv),bottom+12,text=str(uv//1000),fill=c["text_sub"])
        chart.create_text(left-5,top-16,text="MHz",anchor="e",fill=c["text_muted"])
        chart.create_text(right,bottom+32,text="mV",anchor="e",fill=c["text_muted"])
        def line(vals, color):
            coords = [(x(p.uv),y(v)) for p,v in zip(self.points,vals)]
            chart.create_line(*coords, fill=color, width=2)
            return coords
        if self.preview.get():
            line(bases,c["text_muted"])
        coords = line(targets,c["accent"])
        for px,py in coords:
            chart.create_rectangle(px-1,py-1,px+1,py+1,outline=c["accent"])
        px,py = coords[self.selected]
        chart.create_oval(px-4,py-4,px+4,py+4,fill=c["text"],outline=c["accent"])

    def press(self, event):
        left,top,right,bottom = self.plot
        if not (left <= event.x <= right and top <= event.y <= bottom):
            return
        uv = self.points[0].uv + (event.x-left)/(right-left)*(self.points[-1].uv-self.points[0].uv)
        self.chart.focus_set()
        self.select(min(range(len(self.points)),key=lambda i:abs(self.points[i].uv-uv)))
        self.drag = self.phase in ("idle","unavailable")

    def move(self, event):
        if not self.drag:
            return
        _,top,_,bottom = self.plot
        mhz = self.ymin+(bottom-event.y)/(bottom-top)*(self.ymax-self.ymin)
        p = self.points[self.selected]
        delta = round(mhz)*1000-p.base
        try:
            validate_delta(p, delta)
        except ValueError as exc:
            self.status.set(str(exc))
            return
        self.offsets[self.selected] = delta
        self.select(self.selected)

    def set_offsets(self, values):
        for p,d in zip(self.points,values,strict=True):
            if d != p.delta:
                validate_delta(p,d)
        self.offsets = values
        self.select(self.selected)

    def set_target(self):
        values = self.offsets.copy()
        values[self.selected] = self.khz(self.value)-self.points[self.selected].base
        self.set_offsets(values)

    @staticmethod
    def khz(field):
        value = float(field.get())
        if not math.isfinite(value) or abs(value) > 2147483:
            raise ValueError("请输入有效 MHz 数值")
        return round(value*1000)

    def flatten(self):
        target = self.khz(self.value)
        self.set_offsets([d if i < self.selected else target-p.base
                          for i,(p,d) in enumerate(zip(self.points,self.offsets))])

    def shift_all(self):
        delta = self.khz(self.shift)
        self.set_offsets([d+delta for d in self.offsets])

    def load_points(self, points):
        self.studio.read_tuning(points)
        self.display_points(points)

    def display_points(self, points):
        uv = self.points[self.selected].uv
        self.points = points
        self.offsets = [p.delta for p in points]
        self.select(min(range(len(points)), key=lambda i: abs(points[i].uv - uv)))

    def reload(self):
        if self.dirty() and not messagebox.askyesno("VF 曲线","放弃草稿并读取驱动？",parent=self.window):
            return
        self.load_points(curve_tables(self.device)[0])

    def display_memory(self, setting):
        self.memory.set(setting.text)
        self.confirmed_memory_offset = setting.text
        self.memory_range.set(f"显存偏移范围 {setting.limits}")
        self.display_memory_clock(self.memory_clock)

    def display_memory_clock(self, clock):
        self.memory_clock = clock
        text = f"当前显存 {clock} · 已读回偏移 {self.confirmed_memory_offset} MHz"
        if self.memory_detail.get() != text:
            self.memory_detail.set(text)

    def apply_memory(self):
        self.studio.apply_tuning("memory",self.memory.get())
        self.status.set("显存偏移已应用并读回")

    def import_slot(self):
        path = filedialog.askopenfilename(parent=self.window, title="选择小飞机的显卡配置文件",
                                          initialdir=AB/"Profiles", filetypes=[("显卡配置","*.cfg")])
        if not path:
            return
        slot = simpledialog.askinteger("导入 VF 曲线", "档位编号（1–5）", minvalue=1, maxvalue=5,
                                       parent=self.window)
        if slot is None:
            return
        if self.dirty() and not messagebox.askyesno("导入档位","用档位曲线替换当前草稿？",parent=self.window):
            return
        self.set_offsets(profile_offsets(Path(path), slot, self.points))
        self.status.set(f"档位 {slot} 的逐点偏移已载入草稿，点击“应用并读回”写入显卡")

    def apply(self):
        changed = sum(p.delta != d for p,d in zip(self.points,self.offsets))
        if messagebox.askyesno("应用 VF 曲线", f"将 {changed} 个核心节点的偏移写入显卡？",parent=self.window):
            self.load_points(apply_curve(self.device,self.points,self.offsets))
            self.status.set("曲线已应用，全部节点读回一致")

    def start(self):
        if not messagebox.askyesno("NVIDIA OC Scanner","驱动将给显卡加负载并自动调校，可能替换当前超频设置。现在开始？",parent=self.window):
            return
        self.scanner.start()
        self.phase = "running"
        self.status.set("驱动已接受扫描请求，等待进度…")
        self.sync_controls()

    def stop(self):
        self.scanner.stop()
        self.phase = "stopping"
        self.status.set("已请求停止，等待驱动确认…")
        self.sync_controls()

    def read_scan(self):
        if self.saved_scan:
            self.preview_scan()
        else:
            self.scanner.request_result()
            self.requesting_result = True
            self.phase = "reading"
            self.status.set("正在读取驱动保存的扫描结果…")
            self.sync_controls()

    def preview_scan(self):
        live, _ = curve_tables(self.device)
        # The scanner table can also include memory-clock or fixed-voltage slots.
        # Only preview the voltage-based programmable core slots identified by GetInfo.
        all_offsets = dict(self.saved_scan)
        offsets = {p.slot: all_offsets[p.slot] for p in live if p.slot in all_offsets}
        if not offsets:
            raise RuntimeError("扫描结果没有当前显卡可编辑的核心节点")
        self.load_points(live)
        self.set_offsets([offsets[p.slot] if p.slot in offsets else p.delta for p in live])
        effect = "与驱动读回一致" if not self.dirty() else "已载入草稿"
        self.status.set(f"扫描返回 {len(offsets)} 个核心节点，{effect}")

    def restore_scan(self):
        scan = self.saved_scan
        message = "将上次 OC Scanner 返回的核心 VF 曲线应用到显卡，并逐点读回。"
        if self.dirty():
            message += "\n当前未应用的草稿将被替换。"
        if not messagebox.askyesno("恢复扫描曲线", message, parent=self.window):
            return
        if self.phase != "idle" or self.saved_scan != scan:
            raise RuntimeError("驱动扫描状态已改变，请重新确认恢复")
        restored = restore_scan_curve(self.device, scan)
        self.load_points(restored)
        self.status.set(f"已恢复扫描曲线，{len(restored)} 个核心节点全部读回一致")

    def restore_zero(self):
        message = "将所有可编辑的核心节点偏移设为 0 MHz，使目标曲线回到灰色基准线。"
        if self.dirty():
            message += "\n当前未应用的草稿将被替换。"
        if not messagebox.askyesno("恢复零偏移曲线", message, parent=self.window):
            return
        if self.phase not in ("idle", "unavailable"):
            raise RuntimeError("驱动扫描状态已改变，请在扫描空闲时恢复")
        restored = restore_zero_curve(self.device)
        self.load_points(restored)
        self.status.set(f"已恢复零偏移曲线，{len(restored)} 个核心节点读回均为 0 MHz")

    def poll(self):
        self.timer = None
        while True:
            try:
                event = self.scanner.events.get_nowait()
            except Empty:
                break
            if event[0] == "progress":
                if self.phase != "stopping":
                    self.phase = "running"
                    self.status.set(f"NVIDIA OC Scanner · {event[1]}%")
            elif event[0] == "result":
                was_running = self.phase in ("running","stopping")
                self.phase = "idle"
                self.status.set(scan_result_text(*event[1:5]))
                if event[1] & 4 and not event[1] & (8 | 16):
                    self.saved_scan = event[5]
                if was_running and not self.dirty():
                    self.invoke(lambda: self.load_points(curve_tables(self.device)[0]))
                if self.requesting_result:
                    self.requesting_result = False
                    if self.saved_scan:
                        self.invoke(self.preview_scan)
                    elif event[1] & 4:
                        self.status.set("扫描完成，驱动只返回汇总值，没有返回逐点偏移")
            else:
                self.phase = "unavailable"
                self.status.set(event[1])
            self.sync_controls()
        if self.window.state() != "withdrawn" or self.phase not in ("idle","unavailable"):
            self.timer = self.window.after(350,self.poll)
