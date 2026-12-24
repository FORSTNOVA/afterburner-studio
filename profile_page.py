import tkinter as tk
from tkinter import ttk

from gpu_profiles import SLOT_COUNT
from selection_controls import Switch


class ProfilePage:
    """UI controller for the GPU profile slots and startup tab."""

    def __init__(self, app, slots_body, startup_body):
        self.app = app

        self._slots = {}
        self._selected_slot = 1
        self._initialized = False
        self._startup_options = [None]
        self._saved_startup = None

        self._name_var = tk.StringVar()
        self._startup_enabled_var = tk.BooleanVar(value=False)
        self._startup_slot_var = tk.StringVar()

        self._slot_buttons = {}
        self._build_slots_card(slots_body)
        self._build_startup_card(startup_body)
        self._render_selected_slot()
        self.loading("正在读取 Windows 启动设置…")

    def _s(self, px):
        return round(px * self.app.scale)

    def _build_slots_card(self, parent):
        header = ttk.Frame(parent, style="Card.TFrame")
        header.pack(fill="x", pady=(0, self._s(8)))
        header.columnconfigure(0, weight=1)

        ttk.Label(
            header,
            text="显卡档位",
            style="CardTitle.TLabel",
            anchor="w",
        ).grid(row=0, column=0, sticky="w")
        ttk.Label(
            header,
            text="仅保存驱动已生效的参数",
            style="CardHint.TLabel",
            anchor="e",
        ).grid(row=0, column=1, sticky="e", padx=(self._s(8), 0))

        bar = ttk.Frame(parent, style="Card.TFrame")
        bar.pack(fill="x", pady=(0, self._s(10)))
        gap = self._s(6)
        for idx, slot_num in enumerate(range(1, SLOT_COUNT + 1)):
            bar.columnconfigure(idx, weight=1, uniform="profile_slots")
            btn = ttk.Button(
                bar,
                text=str(slot_num),
                style="TButton",
                command=lambda n=slot_num: self._on_select_slot(n),
            )
            padx = (0, gap) if idx < SLOT_COUNT - 1 else 0
            btn.grid(row=0, column=idx, sticky="ew", padx=padx)
            self._slot_buttons[slot_num] = btn

        name_row = ttk.Frame(parent, style="Card.TFrame")
        name_row.pack(fill="x", pady=(0, self._s(8)))
        name_row.columnconfigure(1, weight=1)

        ttk.Label(
            name_row,
            text="档位名称",
            style="CardSub.TLabel",
            anchor="w",
        ).grid(row=0, column=0, sticky="w", padx=(0, self._s(8)))
        self._name_entry = ttk.Entry(
            name_row,
            textvariable=self._name_var,
            style="TEntry",
            width=1,
        )
        self._name_entry.grid(row=0, column=1, sticky="ew")

        overview_box = ttk.Frame(parent, style="Card.TFrame")
        overview_box.pack(fill="x", pady=(0, self._s(10)))

        init_wrap = self._s(480)
        self._line1_label = ttk.Label(
            overview_box,
            text="",
            style="CardHint.TLabel",
            anchor="w",
            justify="left",
            wraplength=init_wrap,
        )
        self._line1_label.pack(fill="x", pady=(0, self._s(2)))

        self._line2_label = ttk.Label(
            overview_box,
            text="",
            style="CardHint.TLabel",
            anchor="w",
            justify="left",
            wraplength=init_wrap,
        )
        self._line2_label.pack(fill="x")

        overview_box.bind("<Configure>", self._on_overview_resize)

        actions = ttk.Frame(parent, style="Card.TFrame")
        actions.pack(fill="x")
        btn_gap = self._s(8)

        self._save_btn = ttk.Button(
            actions,
            text="保存当前",
            style="Accent.TButton",
            command=self._on_save_slot,
        )
        self._save_btn.pack(side="left", padx=(0, btn_gap))

        self._apply_btn = ttk.Button(
            actions,
            text="应用档位",
            style="TButton",
            command=self._on_apply_slot,
        )
        self._apply_btn.pack(side="left", padx=(0, btn_gap))

        self._rename_btn = ttk.Button(
            actions,
            text="重命名",
            style="TButton",
            command=self._on_rename_slot,
        )
        self._rename_btn.pack(side="left", padx=(0, btn_gap))

        self._delete_btn = ttk.Button(
            actions,
            text="删除",
            style="TButton",
            command=self._on_delete_slot,
        )
        self._delete_btn.pack(side="left")

    def _build_startup_card(self, parent):
        heading = ttk.Frame(parent, style="Card.TFrame")
        heading.pack(fill="x", pady=(0, self._s(3)))
        ttk.Label(heading, text="开机自启", style="CardTitle.TLabel").pack(side="left")
        self._startup_check = Switch(heading, self._startup_enabled_var,
                                     self._sync_startup_controls, self.app.scale)
        self._startup_check.pack(side="right")
        ttk.Label(parent, text="登录 Windows 后收进托盘。启动时按住 Shift 可跳过本次调校。",
                  style="CardSub.TLabel").pack(anchor="w", pady=(0, self._s(8)))

        row = ttk.Frame(parent, style="Card.TFrame")
        row.pack(fill="x", pady=(0, self._s(6)))
        row.columnconfigure(1, weight=1)

        ttk.Label(
            row,
            text="启动档位",
            style="CardSub.TLabel",
            anchor="w",
        ).grid(row=0, column=0, sticky="w", padx=(0, self._s(8)))

        self._startup_combo = ttk.Combobox(
            row,
            textvariable=self._startup_slot_var,
            values=(),
            state="disabled",
            style="TCombobox",
            width=1,
        )
        self._startup_combo.grid(row=0, column=1, sticky="ew")
        self._startup_combo.bind("<<ComboboxSelected>>", lambda _: self._sync_startup_controls())

        self._save_startup_btn = ttk.Button(
            row,
            text="保存启动设置",
            style="Accent.TButton",
            command=self._on_save_startup,
        )
        self._save_startup_btn.grid(
            row=0,
            column=2,
            sticky="e",
            padx=(self._s(10), 0),
        )

        status_box = ttk.Frame(parent, style="Card.TFrame")
        status_box.pack(fill="x")

        self._status_label = ttk.Label(
            status_box,
            text="",
            style="CardHint.TLabel",
            anchor="w",
            justify="left",
            wraplength=self._s(480),
        )
        self._status_label.pack(fill="x")
        status_box.bind("<Configure>", self._on_status_resize)

    def show_slots(self, slots):
        self._slots = dict(slots)

        if not self._initialized:
            self._selected_slot = min(self._slots) if self._slots else 1
            self._initialized = True

        self._render_selected_slot()

    def show_startup(self, enabled, startup_slot, status):
        self._startup_check.configure(state="normal", takefocus=True)
        self._startup_enabled_var.set(enabled)
        self._rebuild_startup_options(startup_slot)
        self._saved_startup = (enabled, startup_slot, status)
        self._sync_startup_controls()
        self._sync_slot_buttons()

    def _render_selected_slot(self):
        for slot_num, btn in self._slot_buttons.items():
            occupied = slot_num in self._slots
            selected = slot_num == self._selected_slot
            label = f"{slot_num}  ·  已存" if occupied else str(slot_num)
            style = "Accent.TButton" if selected else "TButton"
            btn.configure(text=label, style=style)

        slot_data = self._slots.get(self._selected_slot)
        if slot_data is not None:
            name, line1, line2 = slot_data
            self._name_var.set(name)
            self._line1_label.configure(text=line1, style="Card.TLabel")
            self._line2_label.configure(text=line2, style="Card.TLabel")
        else:
            self._name_var.set(f"档位 {self._selected_slot}")
            self._line1_label.configure(
                text="此档位为空。保存后可随时预览和应用。",
                style="CardHint.TLabel",
            )
            self._line2_label.configure(text="包含核心、显存、功耗上限、VF 曲线和风扇策略。", style="CardHint.TLabel")
        self._sync_slot_buttons()

    def _sync_slot_buttons(self):
        action_state = "normal" if self._selected_slot in self._slots else "disabled"
        ready = self._saved_startup is not None
        self._save_btn.configure(state="normal" if ready else "disabled")
        self._apply_btn.configure(state=action_state)
        self._rename_btn.configure(state=action_state)
        self._delete_btn.configure(state=action_state if ready else "disabled")

    def loading(self, status):
        self._saved_startup = None
        self._status_label.configure(text=status)
        self._startup_check.configure(state="disabled", takefocus=False)
        for widget in (self._startup_combo, self._save_startup_btn, self._save_btn, self._delete_btn):
            widget.configure(state="disabled")

    def _rebuild_startup_options(self, startup_slot):
        self._startup_options = [None, *sorted(self._slots)]
        labels = ["仅监控，不应用档位"]
        for number in self._startup_options[1:]:
            labels.append(f"{number} 号 · {self._slots[number][0]}")
        if startup_slot not in self._startup_options:
            self._startup_options.append(startup_slot)
            labels.append(f"{startup_slot} 号档已缺失，请重新选择")
        self._startup_combo.configure(values=labels)
        self._startup_combo.current(self._startup_options.index(startup_slot))

    def _sync_startup_controls(self):
        enabled = self._startup_enabled_var.get()
        self._startup_combo.configure(state="readonly" if enabled else "disabled")
        old_enabled, old_slot, status = self._saved_startup
        selected = self._startup_options[self._startup_combo.current()]
        changed = enabled != old_enabled or (enabled and selected != old_slot)
        if changed:
            status = "尚未保存 · 点击“保存启动设置”后生效"
        self._status_label.configure(text=status, style="Card.TLabel" if changed else "CardHint.TLabel")
        self._save_startup_btn.configure(state="normal" if enabled or old_enabled or old_slot else "disabled")

    def _on_overview_resize(self, event):
        wrap = max(1, event.width - self._s(4))
        self._line1_label.configure(wraplength=wrap)
        self._line2_label.configure(wraplength=wrap)

    def _on_status_resize(self, event):
        wrap = max(1, event.width - self._s(4))
        self._status_label.configure(wraplength=wrap)

    def _on_select_slot(self, slot_num):
        self._selected_slot = slot_num
        self._initialized = True
        self._render_selected_slot()

    def _on_save_slot(self):
        slot_num = self._selected_slot
        name = self._name_var.get().strip()
        self.app.action(lambda: self.app.save_slot(slot_num, name))

    def _on_apply_slot(self):
        slot_num = self._selected_slot
        self.app.action(lambda: self.app.apply_slot(slot_num))

    def _on_rename_slot(self):
        slot_num = self._selected_slot
        name = self._name_var.get().strip()
        self.app.action(lambda: self.app.rename_slot(slot_num, name))

    def _on_delete_slot(self):
        slot_num = self._selected_slot
        self.app.action(lambda: self.app.delete_slot(slot_num))

    def _on_save_startup(self):
        enabled = self._startup_enabled_var.get()
        idx = self._startup_combo.current()
        slot = self._startup_options[idx] if enabled else None
        self.app.action(lambda: self.app.save_startup(enabled, slot))
