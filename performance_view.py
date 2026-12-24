"""Local replay of a performance log. The capture path does not draw charts."""
import bisect
import csv
import math
import tkinter as tk
from tkinter import font, ttk

from performance_log import HEADERS, PREVIOUS_HEADERS, METRICS, FPS, CPU_CLOCK, GPU_VOLTAGE


def read_series(path):
    with path.open(encoding="utf-8-sig", newline="") as stream:
        reader = csv.DictReader(stream)
        columns = tuple(reader.fieldnames or ())
        if columns not in (HEADERS, PREVIOUS_HEADERS, tuple(k for k in PREVIOUS_HEADERS if k != GPU_VOLTAGE)):
            raise ValueError("请选择独立版导出的性能日志 CSV")
        rows = list(reader)
    if not rows:
        raise ValueError("日志中还没有采样")
    times = []
    series = {name:[] for name in METRICS if name in columns}
    target = rows[0]["游戏进程"], rows[0]["PID"]
    for line,row in enumerate(rows,2):
        if None in row or None in row.values() or (row["游戏进程"],row["PID"])!=target:
            raise ValueError(f"第 {line} 行的字段或进程与本次记录不符")
        t = float(row["经过秒数"])
        if not math.isfinite(t) or t<0 or (times and times[-1]>t):
            raise ValueError(f"第 {line} 行的时间无效")
        times.append(t)
        for name,points in series.items():
            value = float(row[name]) if row[name] else None
            if value is not None and not math.isfinite(value):
                raise ValueError(f"第 {line} 行的 {name} 无效")
            points.append(value)
    notes = [row["采样状态"] for row in rows]
    if "采样进程" in columns:
        for i,row in enumerate(rows):
            if row["采样进程"] and row["采样 PID"] != row["PID"]:
                notes[i] = f'{row["采样进程"]} (PID {row["采样 PID"]})  {notes[i]}'.rstrip()
    return target, times, series, notes


def show_recording(root,path):
    (game,pid),times,series,notes = read_series(path)
    win = tk.Toplevel(root)
    win.title(f"性能日志 · {path.name}")
    win.bind("<Escape>",lambda _event:win.destroy())
    ui_font = font.nametofont("TkDefaultFont",root=win)
    line_height = ui_font.metrics("linespace")
    width = min(win.winfo_screenwidth()-50,max(820,line_height*40))
    height = min(win.winfo_screenheight()-80,max(520,line_height*24))
    win.geometry(f"{width}x{height}")
    body = ttk.Frame(win,style="App.TFrame",padding=12)
    body.pack(fill="both",expand=True)
    ttk.Label(body,text=f"{game}   PID {pid}   ·   {times[-1]:.1f} 秒   ·   {len(times)} 个采样",
              style="Footer.TLabel").pack(anchor="w")
    controls = ttk.Frame(body,style="App.TFrame")
    controls.pack(fill="x",pady=6)
    selections = [tk.StringVar(win,value=name) for name in (FPS,CPU_CLOCK)]
    chart = tk.Canvas(body,bg="#111720",highlightthickness=0,width=700,height=320)
    chart.pack(fill="both",expand=True)
    detail = tk.StringVar(win)
    ttk.Label(body,textvariable=detail,style="Footer.TLabel",wraplength=780).pack(fill="x",pady=4)
    limits = {}
    for name,vals in series.items():
        available = [v for v in vals if v is not None]
        if available:
            limits[name] = min(available),max(available)
    widths = [ui_font.measure(f"{v:.1f}") for pair in limits.values() for v in pair]
    left,right = max(widths,default=0)+16,18
    colors = ("#2DD4BF","#FBBF60")

    def x_at(t):
        span = max(1,chart.winfo_width()-left-right)
        return left + span*t/max(times[-1],1)

    def inspect(i):
        chart.delete("cursor")
        x = x_at(times[i])
        chart.create_line(x,8,x,chart.winfo_height()-line_height-8,fill="#9AA8BC",dash=(3,4),tags="cursor")
        cells = [f"{times[i]:.2f} s"]
        for var in selections:
            name = var.get()
            value = series[name][i]
            cells.append(f"{name}  {value:g}" if value is not None else f"{name}  —")
        if notes[i]:
            cells.append(notes[i])
        detail.set("   ·   ".join(cells))

    def draw(_event=None):
        chart.delete("all")
        width,height = chart.winfo_width(),chart.winfo_height()
        if width<=left+right or height<5*line_height:
            return
        for track,(var,color) in enumerate(zip(selections,colors)):
            name = var.get()
            vals = series[name]
            track_height = (height-line_height-14)/2
            top = 5+track*track_height
            bottom = top+track_height-8
            chart.create_text(left,top,anchor="nw",text=name,fill=color,font=ui_font)
            if name not in limits:
                chart.create_text(left,bottom-10,anchor="w",text="本段无有效读数",fill="#9AA8BC")
                continue
            low,high = limits[name]
            plot_top = top+line_height+5
            for y,v in ((plot_top,high),(bottom,low)):
                chart.create_line(left,y,width-right,y,fill="#293445")
                chart.create_text(left-6,y,text=f"{v:.1f}",anchor="e",fill="#9AA8BC",font=ui_font)
            points = []
            def finish():
                if len(points)>=4:
                    chart.create_line(points,fill=color,width=2)
                elif points:
                    x,y = points
                    chart.create_oval(x-2,y-2,x+2,y+2,fill=color,outline="")
                points.clear()
            for t,v in zip(times,vals):
                if v is None:
                    finish()
                else:
                    ratio = (v-low)/(high-low) if high>low else .5
                    points.extend((x_at(t),bottom-ratio*(bottom-plot_top)))
            finish()
        chart.create_text(left,height-2,text="0 s",anchor="sw",fill="#9AA8BC",font=ui_font)
        chart.create_text(width-right,height-2,text=f"{times[-1]:.1f} s",anchor="se",fill="#9AA8BC",font=ui_font)
        inspect(len(times)-1)

    def hover(event):
        t = max(0,event.x-left)*max(times[-1],1)/max(1,chart.winfo_width()-left-right)
        i = min(len(times)-1,bisect.bisect_left(times,t))
        if i and t-times[i-1]<times[i]-t:
            i -= 1
        inspect(i)

    for var in selections:
        box = ttk.Combobox(controls,textvariable=var,values=tuple(series),width=25,state="readonly")
        box.pack(side="left",padx=(0,8))
        box.bind("<<ComboboxSelected>>",draw)
    chart.bind("<Configure>",draw)
    chart.bind("<Motion>",hover)
