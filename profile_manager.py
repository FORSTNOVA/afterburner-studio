"""GPU profile actions, shared by the settings page and logon launch."""
from dataclasses import asdict, replace
from pathlib import Path
import subprocess
import sys
from threading import Thread
from tkinter import messagebox

from gpu_profiles import Slot, load_slots, profile_name, write_slot
import windows_startup


def check_editor(app):
    editor = app.curve_editor
    if editor is not None:
        if editor.phase not in ("idle", "unavailable"):
            raise RuntimeError("请等待 OC Scanner 结束后再操作显卡档位")
        if editor.dirty():
            raise ValueError("请先应用或放弃 VF 编辑器中的曲线草稿")


def apply_profile(app, number, slot):
    check_editor(app)
    try:
        result = app.gpu.tune("profile-apply", asdict(slot.settings))
        if result != slot.settings:
            raise RuntimeError("显卡档位读回不一致，请检查当前参数")
    finally:
        app.read_tuning()
    app.status.set(f"已应用 {number} 号档「{slot.name}」 · {len(result.curve)} 个 VF 节点和显卡参数读回一致")


def apply_at_login(app, number):
    startup = windows_startup.query()
    if not startup.enabled or startup.slot != number:
        raise RuntimeError("启动参数与 Windows 中已保存的登录任务不符，未应用显卡档位")
    startup.check_path()
    slots = load_slots()
    if number not in slots:
        raise ValueError(f"启动时找不到 {number} 号档，未更改显卡参数")
    apply_profile(app, number, slots[number])


class ProfileManager:
    def __init__(self, app, slots_body, startup_body, slots):
        from profile_page import ProfilePage

        self.app = app
        self.scale = app.scale
        self.action = app.action
        self.startup = None
        self.busy = False
        self.view = ProfilePage(self, slots_body, startup_body)
        self.show_slots(slots)
        self.query_startup()

    def show_slots(self, slots):
        self.slots = slots
        self.view.show_slots({n: slot.preview() for n, slot in slots.items()})
        if self.startup is not None:
            self.show_startup(self.startup)

    def show_startup(self, state):
        self.startup = state
        if not state.enabled:
            label = "开机自启已关闭"
        elif state.path != Path(sys.executable):
            label = "自启任务指向其他路径，请重新保存启动设置"
        elif state.slot is None:
            label = "已开启 · 登录后只启动监控"
        elif state.slot not in self.slots:
            label = f"启动档位 {state.slot} 缺失，请重新选择"
        else:
            label = f"已开启 · 登录后应用 {state.slot} 号档「{self.slots[state.slot].name}」"
        self.view.show_startup(state.enabled, state.slot, label)

    def query_startup(self):
        self._schedule(windows_startup.query, "正在读取 Windows 启动设置…")

    def _schedule(self, operation, message):
        # Only the short-lived scheduler query/change runs in the background.
        # Never run PowerShell on a monitoring tick or on normal app startup.
        self.busy = True
        self.startup = None
        self.view.loading(message)
        result = []

        def run():
            try:
                result.append(operation())
            except (ValueError, OSError, RuntimeError, subprocess.SubprocessError) as exc:
                result.append(exc)

        def finish():
            if worker.is_alive():
                self.app.root.after(75, finish)
                return
            self.busy = False
            answer, = result
            if isinstance(answer, Exception):
                self.view.loading("启动设置读取或保存失败，请切换页面后重试")
                self.app.status.set(str(answer))
                messagebox.showerror("开机自启", str(answer), parent=self.app.root)
            else:
                self.show_startup(answer)

        worker = Thread(target=run, name="StudioTaskScheduler")
        worker.start()
        self.app.root.after(75, finish)

    def save_slot(self, number, name):
        name = profile_name(name)
        if self.startup is None:
            raise RuntimeError("需先读取启动设置，才能确认是否在覆盖开机档位")
        if number in self.slots or self.startup.slot == number:
            text = f"用驱动当前已生效的参数覆盖 {number} 号档？"
            if self.startup.slot == number:
                text += "\n这个档位用于登录自启，下次登录将应用新参数。"
            if not messagebox.askyesno("覆盖档位", text, parent=self.app.root, default="no"):
                return
        check_editor(self.app)
        slot = Slot(name, self.app.gpu.tune("profile-read"))
        self.show_slots(write_slot(number, slot))
        self.app.status.set(f"已保存 {number} 号档「{name}」 · 已从驱动读取 {len(slot.settings.curve)} 个 VF 节点")

    def rename_slot(self, number, name):
        slot = replace(self.slots[number], name=profile_name(name))
        self.show_slots(write_slot(number, slot))
        self.app.status.set(f"{number} 号档已重命名为「{slot.name}」")

    def delete_slot(self, number):
        if self.startup is None:
            raise RuntimeError("请先读取启动设置")
        if self.startup.slot == number:
            raise ValueError("此档位已用于自启，请先更换启动档位或关闭自启并保存")
        if messagebox.askyesno("删除档位", f"删除 {number} 号档「{self.slots[number].name}」？\n"
                              "当前显卡参数保持不变。", parent=self.app.root, default="no"):
            self.show_slots(write_slot(number, None))
            self.app.status.set(f"已删除 {number} 号档")

    def apply_slot(self, number):
        slot = self.slots[number]
        text = "\n".join((f"应用 {number} 号档「{slot.name}」到当前显卡？", *slot.settings.preview()))
        if messagebox.askyesno("应用显卡档位", text, parent=self.app.root, default="no"):
            apply_profile(self.app, number, slot)

    def save_startup(self, enabled, number):
        if number is not None:
            if number not in self.slots:
                raise ValueError("请先选择一个已保存的启动档位")
            slot = self.slots[number]
            self.app.gpu.tune("profile-check", asdict(slot.settings))
            text = "\n".join((f"每次登录后自动应用 {number} 号档「{slot.name}」？",
                              *slot.settings.preview(), "超频设置不稳定可能导致黑屏或闪退。仅选择已验证的档位。"))
            if not messagebox.askyesno("确认自动调校", text, parent=self.app.root, default="no"):
                self.show_startup(self.startup)
                return
        self._schedule(lambda: windows_startup.configure(enabled, number), "正在保存 Windows 启动设置…")
