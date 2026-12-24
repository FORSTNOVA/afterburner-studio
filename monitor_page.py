"""Single selection page for built-in and optional sensor sources."""
import tkinter as tk
from tkinter import ttk

from external_sensors import READERS
from metric_catalog import ALL, SOURCES, catalogue, groups_for
from metric_table import MetricTable
from monitor_options import POWER_MODES, toggle_metric
from overlay_layout import edit_layout
from selection_controls import SearchBox, Segments, Switch
from studio_theme import PALETTE as P


class MonitorPage:
    def __init__(self, app, body, labels):
        self.app, self.labels = app, labels
        self.native_values = {}
        self.metrics = ()
        self.details = {}
        self.source = tk.StringVar(body, ALL)
        self.scope = tk.StringVar(body, "all")
        self.search = tk.StringVar(body)
        self.summary = tk.StringVar(body)
        s = app.scale
        style = ttk.Style(body)
        style.configure("Selector.TLabel", font=("Microsoft YaHei UI", -round(16*s), "bold"),
                        background=P["surface"], foreground=P["text"])
        style.configure("SelectorSub.TLabel", font=("Microsoft YaHei UI", -round(12*s)),
                        background=P["surface"], foreground=P["text_sub"])
        style.configure("Selector.TButton", font=("Microsoft YaHei UI",-round(12*s)),
                        padding=(round(10*s),round(5*s)))
        style.layout("Selector.TCombobox", [
            ("TButton.rounded", {"sticky": "nswe", "children": [
                ("Combobox.padding", {"sticky": "nswe", "children": [
                    ("Combobox.downarrow", {"side": "right", "sticky": "ns"}),
                    ("Combobox.textarea", {"sticky": "nswe"})]})]})])
        style.configure("Selector.TCombobox", padding=(round(9*s), round(6*s)), arrowsize=round(12*s),
                        bordercolor=P["hover"], lightcolor=P["hover"], darkcolor=P["hover"])
        style.map("Selector.TCombobox", fieldbackground=[("readonly", P["hover"])],
                  bordercolor=[], lightcolor=[], darkcolor=[])
        top = app.row(body, pady=0)
        self.display = Switch(top, app.osd, lambda: app.action(app.change_options),s)
        self.display.pack(side="left", padx=(0,round(5*s)))
        title = ttk.Label(top, text="游戏叠层", style="Selector.TLabel", cursor="hand2")
        title.pack(side="left")
        title.bind("<Button-1>", lambda _: self.display.invoke())
        ttk.Label(top, textvariable=self.summary, style="SelectorSub.TLabel").pack(side="left",padx=round(8*s))
        self.settings_button = self._button(top,"采集设置",self.settings)
        self.layout_button = self._button(top,"布局与样式",lambda: edit_layout(app))

        bar = app.row(body, pady=(round(9*s),round(8*s)))
        self.origin = ttk.Combobox(bar, values=SOURCES, textvariable=self.source, state="readonly",
                                   style="Selector.TCombobox", width=9, font=("Microsoft YaHei UI",-round(12*s)))
        self.origin.pack(side="left")
        self.origin.bind("<<ComboboxSelected>>",lambda _: self.filter(True))
        self.query = SearchBox(bar,self.search,s)
        self.query.pack(side="left",fill="x",expand=True,padx=round(7*s))
        self.filters = Segments(bar, (("all","全部"),("monitor","已监控"),("overlay","仅看叠层")),
                                self.scope,lambda: self.filter(True),s)
        self.filters.pack(side="right")
        self.search.trace_add("write",lambda *_: self.filter(True))
        self.query.entry.bind("<Down>",lambda _: self.table.focus_first())
        app.root.bind("<Control-f>",self._find,add="+")
        app.root.bind("<Escape>", self._clear_search, add="+")

        log = ttk.Frame(body, style="Card.TFrame")
        log.pack(side="bottom",fill="x",pady=(round(8*s),0))
        self.logging = Switch(log, app.log_enabled, lambda: app.action(app.toggle_log),s)
        self.logging.pack(side="left",padx=(0,round(5*s)))
        log_label = ttk.Label(log,text="性能日志",style="Card.TLabel",cursor="hand2")
        log_label.pack(side="left")
        log_label.bind("<Button-1>",lambda _:self.logging.invoke())
        self._button(log,"日志目录",app.open_log_directory)
        self.chart_button = self._button(log,"查看曲线",app.open_recording)
        ttk.Label(log,textvariable=app.log_status,style="SelectorSub.TLabel",width=1).pack(
            side="left", fill="x", expand=True,padx=round(8*s))

        self.table = MetricTable(body,s,self.value,lambda m,f: app.action(lambda:self.toggle(m,f)))
        self.table.pack(fill="both",expand=True)
        body.bind("<Unmap>",self._unmap)
        self.refresh()

    def _button(self, parent, title, command):
        button = ttk.Button(parent, text=title, style="Selector.TButton", command=lambda: self.app.action(command))
        button.pack(side="right",padx=(round(6*self.app.scale),0))
        return button

    def _find(self, _):
        if self.table.winfo_ismapped():
            entry = self.query.entry
            entry.focus_set()
            entry.selection_range(0,"end")
            return "break"

    def _clear_search(self, event):
        if self.table.winfo_ismapped() and self.search.get():
            return self.query.clear(event)

    def _unmap(self, _):
        self.metrics = ()
        self.table.set_groups({}, "", False)

    def refresh(self, *, poll=False):
        sources = self.app.external
        for name, detail in self.details.items():
            status = sources.sources[name].status
            if detail.get() != status:
                detail.set(status)
        # Sensor values change frequently. Only regroup when labels or selections change.
        if poll and self.metrics and not any(sources.sources[k].options.enabled for k in READERS):
            self.table.refresh_values()
            return
        metrics = tuple(catalogue(self.app.options,sources,self.labels))
        if poll and self.metrics == metrics:
            self.table.refresh_values()
            if self.source.get() in READERS and not sources.sources[self.source.get()].readings:
                self.filter()
            return
        self.metrics = metrics
        count = sum(item.shown for item in metrics)
        prefix = "" if self.app.options.show_overlay else "已隐藏 · "
        self.summary.set(f"{prefix}已选 {count} 项")
        self.filter()

    def filter(self, reset=False):
        source, scope, query = self.source.get(), self.scope.get(), self.search.get().strip()
        groups = groups_for(self.metrics,source,scope,query)
        if source in READERS and not self.app.external.sources[source].readings:
            selected = self.app.external.sources[source]
            empty = (f"{source} 暂无可用指标\n{selected.status}" if selected.options.enabled else
                     f"{source} 未启用\n在「采集设置」中开启此数据源")
        elif query:
            empty = "没有匹配的指标\n换个关键词，或按 Esc 清空搜索"
        elif scope == "overlay":
            empty = "还没有选择显示项\n在「全部」里勾选「游戏显示」"
        else:
            empty = "当前来源没有已监控的指标"
        self.table.set_groups(groups, empty, bool(query or scope != "all"),reset)

    def toggle(self, metric, field):
        if not metric.source:
            self.app.apply_options(toggle_metric(self.app.options,metric.key,field))
        else:
            source = self.app.external.sources[metric.source]
            updated = toggle_metric(source.options,metric.key,field)
            updated.save(source.name)
            source.options = updated
            self.app.external.next_poll = 0
            self.app.layout_overlay()
            self.refresh()

    def reset(self):
        self.native_values.clear()
        self.table.refresh_values()

    def value(self, metric):
        if metric.source:
            readings = self.app.external.sources[metric.source].readings
            return readings[metric.key].value if metric.key in readings else "等待采样"
        if metric.key not in self.native_values:
            return "等待游戏" if metric.key in ("fps","ms","low","game") else "等待采样"
        reading = self.native_values[metric.key]
        if reading not in ("采样中","—"):
            if metric.key in ("fps","low"):
                return reading+" FPS"
            if metric.key == "ms":
                return reading+" ms"
        return reading

    def update_values(self, values):
        # The frame loop later adds external readings to this dictionary.
        self.native_values = values.copy()
        self.table.refresh_values()

    def set_enabled(self, source, variable):
        try:
            self.app.external.set_enabled(source, variable.get())
        finally:
            variable.set(source.options.enabled)
        self.app.layout_overlay()
        self.refresh()

    def settings(self):
        app, s = self.app, self.app.scale
        win = tk.Toplevel(app.root)
        win.withdraw()
        win.title("采集设置")
        win.transient(app.root)
        win.resizable(False,False)
        panel = ttk.Frame(win, style="Card.TFrame", padding=round(17*s))
        panel.pack(fill="both",expand=True)
        ttk.Label(panel,text="GPU 功耗",style="Selector.TLabel").pack(anchor="w")
        line = app.row(panel,pady=round(8*s))
        app.mode_buttons = {}
        for mode, title in POWER_MODES.items():
            app.mode_buttons[mode] = app.button(line,title,lambda m=mode:app.change_power_mode(m),
                                                accent=mode==app.power_mode)
        ttk.Label(panel,text="低内存模式下，功耗读数前的 ~ 表示估算值。",style="SelectorSub.TLabel").pack(anchor="w")
        app._divider(panel,pady=round(13*s))
        ttk.Label(panel,text="数据源",style="Selector.TLabel").pack(anchor="w")
        for name, source in app.external.sources.items():
            line = app.row(panel,pady=(round(10*s),0))
            title = "CPU 逐核心与封装" if source is app.external.cpu else name
            ttk.Label(line,text=title,style="Card.TLabel").pack(side="left")
            enabled = tk.BooleanVar(win,source.options.enabled)
            switch = Switch(line,enabled,lambda src=source,v=enabled:app.action(lambda:self.set_enabled(src,v)),s)
            switch.pack(side="right")
            self.details[name] = tk.StringVar(win,source.status)
            ttk.Label(panel,style="SelectorSub.TLabel",textvariable=self.details[name],
                      wraplength=round(385*s),justify="left").pack(anchor="w")
        def done():
            self.details.clear()
            app.mode_buttons.clear()
            win.destroy()
        win.protocol("WM_DELETE_WINDOW",done)
        win.bind("<Escape>",lambda _: done())
        controls = app.row(panel,pady=(round(16*s),0))
        ttk.Label(controls,text="更改自动保存",style="SelectorSub.TLabel").pack(side="left")
        ttk.Button(controls,text="完成",style="Accent.TButton",command=done).pack(side="right")
        win.update_idletasks()
        x = app.root.winfo_rootx()+(app.root.winfo_width()-win.winfo_reqwidth())//2
        y = app.root.winfo_rooty()+(app.root.winfo_height()-win.winfo_reqheight())//2
        win.geometry(f"+{x}+{y}")
        win.deiconify()
        win.grab_set()
