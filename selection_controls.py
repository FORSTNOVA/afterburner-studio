"""DPI-scaled controls for the monitor tab. No animation timers."""
import tkinter as tk
from tkinter import font

from studio_theme import PALETTE as P, rounded_rect


class Control(tk.Canvas):
    def __init__(self, parent, variable, scale, width, height, *, entry=False):
        self.scale, self.variable = scale, variable
        super().__init__(parent, width=width, height=height, bg=P["surface"], bd=0,
                         highlightthickness=0, takefocus=not entry, cursor="xterm" if entry else "hand2")
        self.hover = False
        self.focused = False
        self.bind("<Configure>", self.draw)
        self.bind("<Enter>", lambda _: self.state("hover", True))
        self.bind("<Leave>", lambda _: self.state("hover", False))
        self.bind("<FocusIn>", lambda _: self.state("focused", True))
        self.bind("<FocusOut>", lambda _: self.state("focused", False))
        trace = variable.trace_add("write", self.draw)
        self.bind("<Destroy>", lambda _: variable.trace_remove("write", trace))

    def state(self, name, value):
        setattr(self, name, value)
        self.draw()

    def box(self, bounds, radius, fill, outline=""):
        self.create_polygon(rounded_rect(*bounds, radius), fill=fill, outline=outline,
                            width=max(1, round(self.scale)), tags="chrome")


class Switch(Control):
    def __init__(self, parent, variable, command, scale):
        super().__init__(parent, variable, scale, round(42*scale), round(26*scale))
        self.command = command
        self.bind("<ButtonPress-1>", lambda _: self.focus_set())
        self.bind("<ButtonRelease-1>", self.release)
        for key in ("<space>", "<Return>"):
            self.bind(key, lambda _: self.invoke())
        self.bind("<Left>", lambda _: self.select(False))
        self.bind("<Right>", lambda _: self.select(True))

    def release(self, event):
        if 0 <= event.x < self.winfo_width() and 0 <= event.y < self.winfo_height():
            self.invoke()

    def invoke(self):
        self.select(not self.variable.get())

    def select(self, value):
        if self["state"] != "disabled" and value != self.variable.get():
            self.variable.set(value)
            self.command()

    def draw(self, *_):
        self.delete("all")
        s, w, h = self.scale, self.winfo_width(), self.winfo_height()
        if self.focused:
            self.box((s, s, w-s, h-s), h/2, "", P["accent"])
        on = self.variable.get()
        track = P["accent"] if on else "#465567"
        if self.hover:
            track = "#53E4CF" if on else "#5D6F86"
        self.box((3*s, 3*s, w-3*s, h-3*s), 10*s, track)
        x, y, r = (w-h/2 if on else h/2), h/2, 7*s
        self.create_oval(x-r, y-r, x+r, y+r, fill=P["accent_fg"] if on else P["text"], outline="")


class Segments(Control):
    def __init__(self, parent, choices, variable, command, scale):
        self.choices, self.command = choices, command
        self.font = font.Font(parent, family="Microsoft YaHei UI", size=-round(12*scale))
        self.edges = [round(3*scale)]
        for _, label in choices:
            self.edges.append(self.edges[-1]+self.font.measure(label)+round(21*scale))
        super().__init__(parent, variable, scale, self.edges[-1]+self.edges[0], round(32*scale))
        self.bind("<ButtonPress-1>", lambda _: self.focus_set())
        self.bind("<ButtonRelease-1>", self.release)
        self.bind("<Left>", lambda _: self.move(-1))
        self.bind("<Right>", lambda _: self.move(1))
        self.bind("<Home>", lambda _: self.select(0))
        self.bind("<End>", lambda _: self.select(-1))

    def release(self, event):
        if 0 <= event.y < self.winfo_height():
            for i, right in enumerate(self.edges[1:]):
                if self.edges[i] <= event.x < right:
                    self.select(i)
                    break

    def move(self, delta):
        index = next(i for i, (v, _) in enumerate(self.choices) if v == self.variable.get())
        self.select((index+delta) % len(self.choices))

    def select(self, index):
        value = self.choices[index][0]
        if value != self.variable.get():
            self.variable.set(value)
            self.command()

    def draw(self, *_):
        self.delete("all")
        s, w, h = self.scale, self.winfo_width(), self.winfo_height()
        self.box((s, s, w-s, h-s), 8*s, P["recessed"], P["accent"] if self.focused else P["border"])
        for i, (value, label) in enumerate(self.choices):
            left, right = self.edges[i:i+2]
            active = self.variable.get() == value
            if active:
                self.box((left, 3*s, right, h-3*s), 6*s, P["entry_sel"])
            self.create_text((left+right)/2, h/2, text=label, font=self.font,
                             fill=P["accent"] if active else P["text_sub"])


class SearchBox(Control):
    def __init__(self, parent, variable, scale):
        super().__init__(parent, variable, scale, round(125*scale), round(32*scale), entry=True)
        self.entry = tk.Entry(self, textvariable=variable, font=("Microsoft YaHei UI",-round(12*scale)),
                              bg=P["recessed"], fg=P["text"], insertbackground=P["accent"],
                              selectbackground=P["entry_sel"], selectforeground=P["text"],
                              bd=0, highlightthickness=0, relief="flat")
        self.entry.bind("<FocusIn>", lambda _: self.state("focused", True))
        self.entry.bind("<FocusOut>", lambda _: self.state("focused", False))
        self.entry.bind("<Escape>", self.clear)
        self.entry.place(x=round(27*scale), rely=.5, anchor="w", relwidth=1, width=-round(53*scale))
        self.hint = tk.Label(self, text="搜索指标", bg=P["recessed"], fg=P["text_sub"],
                             font=self.entry["font"], padx=0, pady=0, cursor="xterm")
        self.hint.bind("<Button-1>", lambda _: self.entry.focus_set())
        self.bind("<Button-1>", self.click)

    def clear(self, _):
        self.variable.set("")
        return "break"

    def click(self, event):
        if event.x >= self.winfo_width()-26*self.scale and self.variable.get():
            self.clear(event)
        self.entry.focus_set()

    def draw(self, *_):
        self.delete("chrome")
        s, w, h = self.scale, self.winfo_width(), self.winfo_height()
        border = P["accent"] if self.focused else ("#475B72" if self.hover else P["border"])
        self.box((s, s, w-s, h-s), 7*s, P["recessed"], border)
        ink = P["accent"] if self.focused else P["text_sub"]
        x, y, r = 14*s, h/2-s, 4.3*s
        pen = dict(width=max(1, round(1.4*s)), tags="chrome")
        self.create_oval(x-r, y-r, x+r, y+r, outline=ink, **pen)
        self.create_line(x+.72*r, y+.72*r, x+1.5*r, y+1.5*r, fill=ink, **pen)
        if self.focused or self.variable.get():
            self.hint.place_forget()
        else:
            self.hint.place(x=round(27*s), rely=.5, anchor="w")
        if self.variable.get():
            x, y, r = w-14*s, h/2, 3.4*s
            for d in (-r, r):
                self.create_line(x-r, y-d, x+r, y+d, fill=P["text_sub"], **pen)
