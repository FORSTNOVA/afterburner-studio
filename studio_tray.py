"""Windows notification icon, driven by Tk's existing Windows message loop."""
import ctypes as c
from collections import deque
from ctypes import wintypes as w
from pathlib import Path
import tkinter as tk
from tkinter import ttk

ICON = Path(__file__).resolve().parent / "static/studio.ico"
TITLE = "Afterburner Studio"
MAIN_TITLE = TITLE + " · 独立版"
TRAY_TITLE = TITLE + " notification"
TRAY_MESSAGE = 0x8000 + 41
SUBCLASS_ID = 1
LRESULT = c.c_ssize_t
SubclassProc = c.WINFUNCTYPE(LRESULT,w.HWND,w.UINT,w.WPARAM,w.LPARAM,c.c_size_t,c.c_size_t)


class NotifyIcon(c.Structure):
    _fields_ = [("size",w.DWORD),("window",w.HWND),("id",w.UINT),("flags",w.UINT),
                ("message",w.UINT),("icon",w.HICON),("tip",w.WCHAR*128),
                ("state",w.DWORD),("stateMask",w.DWORD),("info",w.WCHAR*256),
                ("timeout",w.UINT),("title",w.WCHAR*64),("infoFlags",w.DWORD),
                ("guid",c.c_ubyte*16),("balloonIcon",w.HICON)]


def native(library,name,result,*args):
    fn=getattr(library,name)
    fn.argtypes,fn.restype=args,result
    return fn


user=c.WinDLL("user32",use_last_error=True)
controls=c.WinDLL("comctl32",use_last_error=True)
notify=native(c.WinDLL("shell32",use_last_error=True),"Shell_NotifyIconW",w.BOOL,w.DWORD,c.POINTER(NotifyIcon))
attach=native(controls,"SetWindowSubclass",w.BOOL,w.HWND,SubclassProc,c.c_size_t,c.c_size_t)
detach=native(controls,"RemoveWindowSubclass",w.BOOL,w.HWND,SubclassProc,c.c_size_t)
dispatch=native(controls,"DefSubclassProc",LRESULT,w.HWND,w.UINT,w.WPARAM,w.LPARAM)
ancestor=native(user,"GetAncestor",w.HWND,w.HWND,w.UINT)
create_window=native(user,"CreateWindowExW",w.HWND,w.DWORD,w.LPCWSTR,w.LPCWSTR,w.DWORD,
                     c.c_int,c.c_int,c.c_int,c.c_int,w.HWND,w.HMENU,w.HINSTANCE,c.c_void_p)
destroy_window=native(user,"DestroyWindow",w.BOOL,w.HWND)
load_image=native(user,"LoadImageW",w.HANDLE,w.HINSTANCE,w.LPCWSTR,w.UINT,c.c_int,c.c_int,w.UINT)
destroy_icon=native(user,"DestroyIcon",w.BOOL,w.HICON)
register=native(user,"RegisterWindowMessageW",w.UINT,w.LPCWSTR)
create_menu=native(user,"CreatePopupMenu",w.HMENU)
append_menu=native(user,"AppendMenuW",w.BOOL,w.HMENU,w.UINT,c.c_size_t,w.LPCWSTR)
track_menu=native(user,"TrackPopupMenu",w.UINT,w.HMENU,w.UINT,c.c_int,c.c_int,c.c_int,w.HWND,c.c_void_p)
destroy_menu=native(user,"DestroyMenu",w.BOOL,w.HMENU)
foreground=native(user,"SetForegroundWindow",w.BOOL,w.HWND)
post=native(user,"PostMessageW",w.BOOL,w.HWND,w.UINT,w.WPARAM,w.LPARAM)
message_filter=native(user,"ChangeWindowMessageFilterEx",w.BOOL,w.HWND,w.UINT,w.DWORD,c.c_void_p)


def first_instance(startup):
    """Hold a session-local mutex for the GUI process lifetime, never for workers."""
    kernel = c.WinDLL("kernel32", use_last_error=True)
    create = native(kernel, "CreateMutexW", w.HANDLE, c.c_void_p, w.BOOL, w.LPCWSTR)
    handle = create(None, False, r"Local\AfterburnerStudio.Desktop")
    if not handle:
        raise c.WinError(c.get_last_error())
    if c.get_last_error() != 183:  # ERROR_ALREADY_EXISTS
        return True
    if not startup:
        find = native(user, "FindWindowW", w.HWND, w.LPCWSTR, w.LPCWSTR)
        tray = find("STATIC", TRAY_TITLE)
        if tray:
            if not post(tray, TRAY_MESSAGE, 1, 0x202):
                raise c.WinError(c.get_last_error())
        else:
            main = find(None, MAIN_TITLE)
            if main:
                foreground(main)
    return False


class StudioTray:
    def __init__(self,root,exit_app):
        self.root,self.exit_app=root,exit_app
        self.active=False
        self.prompt=None
        self.events=deque()
        self.callback=SubclassProc(self.message)
        self.taskbar_created=register("TaskbarCreated")
        if not self.taskbar_created:
            raise c.WinError(c.get_last_error())
        root.bind("<Unmap>",self.minimized,add="+")
        root.protocol("WM_DELETE_WINDOW",self.ask_close)

    def minimized(self,event):
        if event.widget is self.root and self.root.state()=="iconic":
            self.root.after_idle(self.hide_if_minimized)

    def hide_if_minimized(self):
        if self.root.state()=="iconic":
            self.hide()

    def hide(self):
        if self.active:
            return
        # Use a native window. Tk's own window procedure must always be dispatched by Tcl.
        hwnd=create_window(0,"STATIC",TRAY_TITLE,0x80000000,
                           0,0,0,0,None,None,None,None)
        if not hwnd:
            raise c.WinError(c.get_last_error())
        edge=user.GetSystemMetrics(49)  # SM_CXSMICON
        icon=load_image(None,str(ICON),1,edge,edge,0x10)  # IMAGE_ICON, LR_LOADFROMFILE
        if not icon:
            error=c.WinError(c.get_last_error())
            destroy_window(hwnd)
            self.root.deiconify()
            raise error
        self.data=NotifyIcon(c.sizeof(NotifyIcon),hwnd,1,7,TRAY_MESSAGE,icon,TITLE)
        try:
            # Explorer runs at a lower integrity level than the packaged monitor.
            for msg in (TRAY_MESSAGE,self.taskbar_created):
                if not message_filter(hwnd,msg,1,None):
                    raise c.WinError(c.get_last_error())
            if not attach(hwnd,self.callback,SUBCLASS_ID,0):
                raise c.WinError(c.get_last_error())
            if not notify(0,c.byref(self.data)):  # NIM_ADD
                raise RuntimeError("Windows 未能添加托盘图标")
        except (OSError,RuntimeError):
            destroy_window(hwnd)
            destroy_icon(icon)
            self.root.deiconify()
            raise
        self.active=True
        self.root.withdraw()

    def message(self,hwnd,msg,wp,lp,_id,_ref):
        if self.active and msg==TRAY_MESSAGE and wp==1:
            if lp==0x202:  # WM_LBUTTONUP
                self.events.append(self.restore)
            elif lp==0x205:  # WM_RBUTTONUP
                self.events.append(self.menu)
            return 0
        if self.active and msg==self.taskbar_created:
            self.events.append(self.republish)
        return dispatch(hwnd,msg,wp,lp)

    def poll(self):
        if self.events:
            self.root.after_idle(self.events.popleft())

    def republish(self):
        if self.active and not notify(0,c.byref(self.data)):
            self.restore()
            raise RuntimeError("资源管理器重启后未能恢复托盘图标，已打开主窗口")

    def remove_icon(self):
        if self.active:
            self.active=False
            notify(2,c.byref(self.data))  # NIM_DELETE (Explorer may already have removed it).
            detach(self.data.window,self.callback,SUBCLASS_ID)
            destroy_window(self.data.window)
            destroy_icon(self.data.icon)
            self.events.clear()

    def restore(self):
        self.remove_icon()
        self.root.deiconify()
        self.root.lift()
        foreground(ancestor(self.root.winfo_id(),2))

    def menu(self):
        if not self.active:
            return
        popup=create_menu()
        if not popup:
            raise c.WinError(c.get_last_error())
        try:
            if not append_menu(popup,0,1,"打开主窗口") or not append_menu(popup,0,2,"退出程序"):
                raise c.WinError(c.get_last_error())
            point=w.POINT()
            if not user.GetCursorPos(c.byref(point)):
                raise c.WinError(c.get_last_error())
            hwnd=self.data.window
            foreground(hwnd)
            choice=track_menu(popup,0x102,point.x,point.y,0,hwnd,None)
            post(hwnd,0,0,0)
        finally:
            destroy_menu(popup)
        if choice in (1,2):
            self.restore()
            if choice==2:
                self.exit_app()

    def ask_close(self):
        if self.active:
            self.restore()
        if self.prompt is not None:
            self.prompt.lift()
            return
        win=self.prompt=tk.Toplevel(self.root)
        win.withdraw()
        win.title("关闭 Afterburner Studio")
        win.transient(self.root)
        win.resizable(False,False)
        body=ttk.Frame(win,style="App.TFrame",padding=16)
        body.pack(fill="both",expand=True)
        ttk.Label(body,text="关闭主窗口",style="Title.TLabel").pack(anchor="w")
        ttk.Label(body,text="收进托盘后，游戏监控和叠层会继续运行。",style="Footer.TLabel").pack(pady=(6,14))
        buttons=ttk.Frame(body,style="App.TFrame")
        buttons.pack(anchor="e")
        def choose(action=None):
            win.destroy()
            self.prompt=None
            if action is not None:
                action()
        win.protocol("WM_DELETE_WINDOW",choose)
        win.bind("<Escape>",lambda _e:choose())
        for title,action in (("最小化到托盘",self.hide),("退出程序",self.exit_app),("取消",None)):
            button=ttk.Button(buttons,text=title,command=lambda action=action:choose(action))
            button.pack(side="left",padx=3)
        win.update_idletasks()
        x=self.root.winfo_rootx()+(self.root.winfo_width()-win.winfo_reqwidth())//2
        y=self.root.winfo_rooty()+(self.root.winfo_height()-win.winfo_reqheight())//2
        win.geometry(f"+{max(0,x)}+{max(0,y)}")
        win.deiconify()
        win.grab_set()
        button.focus_set()  # Cancel is the initial keyboard selection.
