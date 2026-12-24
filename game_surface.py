"""A click-through layered child, painted in the monitor process."""
import ctypes as c
from ctypes import wintypes as w
from dataclasses import dataclass
import os

from frame_monitor import user32
from studio_tray import native


def checked(result, func, args):
    if not result:
        raise c.WinError(c.get_last_error(), func.__name__ + " failed")
    return result


def api(dll, name, result, *args):
    fn = native(dll, name, result, *args)
    fn.errcheck = checked
    return fn


gdi = c.WinDLL("gdi32", use_last_error=True)
create = api(user32,"CreateWindowExW",w.HWND,w.DWORD,w.LPCWSTR,w.LPCWSTR,w.DWORD,c.c_int,c.c_int,
             c.c_int,c.c_int,w.HWND,w.HMENU,w.HINSTANCE,c.c_void_p)
context = api(user32,"GetWindowDpiAwarenessContext",w.HANDLE,w.HWND)
set_context = api(user32,"SetThreadDpiAwarenessContext",w.HANDLE,w.HANDLE)
position = api(user32,"SetWindowPos",w.BOOL,w.HWND,w.HWND,c.c_int,c.c_int,c.c_int,c.c_int,w.UINT)
destroy = api(user32,"DestroyWindow",w.BOOL,w.HWND)
get_dc = api(user32,"GetDC",w.HDC,w.HWND)
release_dc = api(user32,"ReleaseDC",c.c_int,w.HWND,w.HDC)
dc_new = api(gdi,"CreateCompatibleDC",w.HDC,w.HDC)
dc_free = api(gdi,"DeleteDC",w.BOOL,w.HDC)
bitmap_new = api(gdi,"CreateCompatibleBitmap",w.HBITMAP,w.HDC,c.c_int,c.c_int)
select = api(gdi,"SelectObject",w.HANDLE,w.HDC,w.HANDLE)
delete = api(gdi,"DeleteObject",w.BOOL,w.HANDLE)
font_new = api(gdi,"CreateFontW",w.HFONT,*([c.c_int]*5),*([w.DWORD]*8),w.LPCWSTR)
stock = api(gdi,"GetStockObject",w.HANDLE,c.c_int)
brush_color = native(gdi,"SetDCBrushColor",w.DWORD,w.HDC,w.DWORD)
text_color = native(gdi,"SetTextColor",w.DWORD,w.HDC,w.DWORD)
background_mode = api(gdi,"SetBkMode",c.c_int,w.HDC,c.c_int)
fill = api(user32,"FillRect",c.c_int,w.HDC,c.POINTER(w.RECT),w.HBRUSH)
draw = api(user32,"DrawTextW",c.c_int,w.HDC,w.LPCWSTR,c.c_int,c.POINTER(w.RECT),w.UINT)
present = api(user32,"UpdateLayeredWindow",w.BOOL,w.HWND,w.HDC,c.POINTER(w.POINT),
              c.POINTER(w.SIZE),w.HDC,c.POINTER(w.POINT),w.DWORD,c.c_void_p,w.DWORD)
COLOR_KEY = 0x030201  # COLORREF for #010203


@dataclass
class TextRun:
    x: int
    y: int
    text: str
    family: str
    pixels: int
    color: str
    right: bool


class GameSurface:
    def __init__(self, parent, geometry):
        self.hwnd = self.dc = self.bitmap = None
        self.fonts = {}
        self.geometry = geometry
        self.parent = parent
        old = set_context(context(parent))
        try:
            # WS_CHILD | WS_DISABLED, WS_EX_LAYERED | TRANSPARENT | NOACTIVATE | NOPARENTNOTIFY.
            self.hwnd = create(0x08080024,"STATIC","Afterburner Studio OSD",0x48000000,
                               *geometry,parent,None,None,None)
        finally:
            set_context(old)
        try:
            self._buffer()
        except OSError:
            self.close()
            raise

    def _buffer(self):
        screen = get_dc(None)
        try:
            self.dc = dc_new(screen)
            self.bitmap = bitmap_new(screen,*self.geometry[2:])
            select(self.dc,self.bitmap)
        finally:
            release_dc(None,screen)
        background_mode(self.dc,1)

    def paint(self, runs, dirty=None):
        _,_,width,height = self.geometry
        dc = self.dc
        brush_color(dc,COLOR_KEY)
        brush = stock(18)  # DC_BRUSH
        if dirty is None:
            fill(dc,c.byref(w.RECT(0,0,width,height)),brush)
        else:
            for rect,_ in dirty:
                fill(dc,c.byref(w.RECT(*rect)),brush)
            runs = (run for _,run in dirty)
        for run in runs:
            if not run.text:
                continue
            face = (run.family,run.pixels)
            if face not in self.fonts:
                self.fonts[face] = font_new(-run.pixels,0,0,0,700,0,0,0,1,0,0,3,0,run.family)
            select(dc,self.fonts[face])
            # A colour-key surface needs opaque glyph edges. Paint shadow and foreground.
            for offset,color in ((1,0x111111),(0,int.from_bytes(bytes.fromhex(run.color[1:]),"little"))):
                x,y = run.x+offset,run.y+offset
                bounds = w.RECT(0 if run.right else x,y-run.pixels,x if run.right else width,y+run.pixels)
                text_color(dc,color)
                draw(dc,run.text,-1,c.byref(bounds),0x924 | (2 if run.right else 0))
        present(self.hwnd,None,None,c.byref(w.SIZE(width,height)),dc,c.byref(w.POINT()),COLOR_KEY,None,1)

    def reveal(self):
        position(self.hwnd,None,*self.geometry,0x50)  # HWND_TOP, NOACTIVATE | SHOWWINDOW

    def close(self):
        if self.hwnd:
            owner = w.DWORD()
            user32.GetWindowThreadProcessId(self.hwnd,c.byref(owner))
            if owner.value == os.getpid():
                destroy(self.hwnd)
            self.hwnd = None
        if self.dc:
            dc_free(self.dc)
        if self.bitmap:
            delete(self.bitmap)
        for font in self.fonts.values():
            delete(font)
