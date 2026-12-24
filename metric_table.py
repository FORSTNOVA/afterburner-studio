"""A fixed heading and a single, keyboard-navigable viewport for sensor rows."""
import tkinter as tk
from tkinter import font, ttk

from metric_catalog import CORE_LOAD, CORE_TEMP
from studio_theme import PALETTE as P, rounded_rect


class MetricTable(tk.Frame):
    def __init__(self, parent, scale, value, toggle):
        super().__init__(parent, bg=P["recessed"], bd=0, highlightthickness=0)
        self.scale, self.value, self.toggle = scale, value, toggle
        self.size = self.ideal_height = round(27*scale)
        self.normal = font.Font(self, family="Microsoft YaHei UI", size=-round(13*scale))
        self.caption = font.Font(self, family="Microsoft YaHei UI", size=-round(12*scale))
        self.bold = font.Font(self, family="Microsoft YaHei UI", size=-round(12*scale), weight="bold")
        self.heading = tk.Canvas(self, bg=P["hover"], width=1, height=round(26*scale), bd=0, highlightthickness=0)
        self.heading.pack(fill="x")
        body = tk.Canvas(self, width=1, height=self.size*5, bg=P["recessed"], bd=0,
                         highlightthickness=0, takefocus=True)
        self.body = body
        style = ttk.Style(self)
        style.layout("Metric.Vertical.TScrollbar", [
            ("Vertical.Scrollbar.trough", {"sticky":"ns", "children":[
                ("Vertical.Scrollbar.thumb", {"sticky":"nswe", "expand":True})]})])
        style.configure("Metric.Vertical.TScrollbar", background="#43546A", troughcolor=P["recessed"],
                        bordercolor=P["recessed"], lightcolor="#43546A", darkcolor="#43546A",
                        gripcount=0, width=round(7*scale), arrowsize=round(7*scale))
        style.map("Metric.Vertical.TScrollbar", background=[("active", "#637792")])
        self.scroll = ttk.Scrollbar(self, command=self._scroll, style="Metric.Vertical.TScrollbar")
        self.scroll.pack(side="right", fill="y")
        body.pack(fill="both", expand=True)
        self.tip = tk.Label(body, font=self.caption, fg=P["text"], bg=P["active"],
                            padx=round(8*scale), pady=round(4*scale), justify="left")
        self.tip_timer = None
        self.shortened = set()
        self.default_closed = {CORE_LOAD, CORE_TEMP}
        self.filtered_closed = set()
        self.groups, self.rows, self.cells = {}, [], {}
        self.top = self.current = 0
        self.capacity = 1
        self.hover = self.pressed = None
        self.focused = False
        self.empty = ""
        self.filtered = False
        body.bind("<Configure>", self._resize)
        body.bind("<Map>", lambda _: self._draw())
        body.bind("<MouseWheel>", self._wheel)
        body.bind("<ButtonPress-1>", self._press)
        body.bind("<ButtonRelease-1>", self._release)
        body.bind("<Motion>", self._point)
        body.bind("<Leave>", lambda _: self._hover(None))
        body.bind("<FocusIn>", lambda _: self._focus(True))
        body.bind("<FocusOut>", lambda _: self._focus(False))
        body.bind("<KeyPress>", self._key)

    def set_groups(self, groups, empty, filtered, reset=False):
        self.groups, self.empty, self.filtered = groups, empty, filtered
        if reset:
            self.filtered_closed.clear()
            self.current = self.top = 0
        self._flatten()

    @property
    def closed(self):
        return self.filtered_closed if self.filtered else self.default_closed

    def _flatten(self):
        self.rows = []
        for group, items in self.groups.items():
            self.rows.append(group)
            if group not in self.closed:
                self.rows.extend(items)
        self.current = max(0, min(self.current, len(self.rows)-1))
        self.top = max(0, min(self.top, len(self.rows)-self.capacity))
        self._draw()

    def _resize(self, event):
        # Fit whole rows, including when a user resizes the window by a few pixels.
        self.capacity = max(1, round(event.height/self.ideal_height))
        self.size = event.height/self.capacity
        self.top = max(0, min(self.top, len(self.rows)-self.capacity))
        s, w = self.scale, event.width
        self.display_x = w-round(42*s)
        self.monitor_x = w-round(114*s)
        self.value_x = w-round(162*s)
        self.value_width = min(round(152*s), round(w*.29))
        self.heading.delete("all")
        for label, x, anchor in (("指标", round(13*s), "w"), ("当前值", self.value_x, "e"),
                                  ("监控", self.monitor_x, "center"), ("游戏显示", self.display_x, "center")):
            self.heading.create_text(x, round(13*s), anchor=anchor, text=label,
                                     font=self.caption, fill="#B8C5D8")
        self._draw()

    def _scroll(self, action, number, unit=None):
        if action == "moveto":
            top = round(float(number)*len(self.rows))
        else:
            top = self.top+int(number)*(self.capacity if unit == "pages" else 1)
        top = min(max(0,len(self.rows)-self.capacity), max(0,top))
        if self.top != top:
            self.top = top
            self.pressed = None
            self._draw()

    def _wheel(self, event):
        if event.delta:
            self._scroll("scroll", -3 if event.delta > 0 else 3)
        return "break"

    def _target(self, event):
        index = self.top+int(event.y/self.size)
        if not (0 <= event.x < self.body.winfo_width() and 0 <= event.y < self.body.winfo_height()
                and index < len(self.rows)):
            return None
        if isinstance(self.rows[index], str):
            return index, "group"
        if event.x >= (self.display_x+self.monitor_x)//2:
            return index, "overlay"
        if event.x >= self.monitor_x-round(30*self.scale):
            return index, "monitor"
        return index, "title"

    def _point(self, event):
        target = self._target(event)
        self._hover(target)

    def _hover(self, target):
        if self.hover == target:
            return
        self._hide_tip()
        previous = self.hover
        self.hover = target
        if previous:
            self._highlight(previous[0])
        if target:
            self._highlight(target[0])
            if target[1] in ("title", "group") and self._clipped(target[0]):
                self.tip_timer = self.after(400, self._show_tip, target[0])
        self.body.configure(cursor="hand2" if target and target[1] != "title" else "")

    def _clipped(self, index):
        row = self.rows[index]
        if index in self.shortened:
            return True
        if isinstance(row, str):
            return False
        _, label, value = self.cells[row.ident]
        return self.body.itemcget(label, "text") != value

    def _hide_tip(self):
        if self.tip_timer is not None:
            self.after_cancel(self.tip_timer)
            self.tip_timer = None
        self.tip.place_forget()

    def _show_tip(self, index):
        self.tip_timer = None
        row = self.rows[index]
        if isinstance(row, str):
            text = row
        else:
            text = f"{row.group} · {row.title}"
            if row.monitored:
                text += "   " + self.cells[row.ident][2]
        self.tip.configure(text=text, wraplength=self.body.winfo_width()-round(36*self.scale))
        offset = index-self.top
        below = offset < self.capacity/2
        self.tip.place(x=round(7*self.scale), y=round((offset+below)*self.size),
                       anchor="nw" if below else "sw")

    def _focus(self, state):
        self.focused = state
        self._highlight(self.current)

    def _highlight(self, index):
        if index < len(self.rows):
            hot = self.hover and self.hover[0] == index
            base = "#1A2533" if isinstance(self.rows[index], str) else P["recessed"]
            selected = self.focused and self.current == index
            self.body.itemconfigure(f"bg{index}", fill=P["active"] if hot or selected else base)
            self.body.itemconfigure(f"focus{index}", state="normal" if selected else "hidden")

    def _press(self, event):
        self._hide_tip()
        self.body.focus_set()
        self.pressed = self._target(event)

    def _release(self, event):
        target = self._target(event)
        pressed, self.pressed = self.pressed, None
        if target and target == pressed:
            index, field = target
            self._move(index)
            self._activate(field)

    def _move(self, index):
        old, self.current = self.current, max(0, min(index, len(self.rows)-1))
        if self.current < self.top:
            self._scroll("scroll", self.current-self.top)
        elif self.current >= self.top+self.capacity:
            self._scroll("scroll", self.current-self.top-self.capacity+1)
        self._highlight(old)
        self._highlight(self.current)

    def focus_first(self):
        if self.rows:
            self.body.focus_set()
            self._move(0 if self.rows[0] in self.closed else 1)
        return "break"

    def _key(self, event):
        offsets = {"Up":-1, "Down":1, "Prior":-self.capacity, "Next":self.capacity,
                   "Home":-len(self.rows), "End":len(self.rows)}
        if self.rows and event.keysym in offsets:
            self._move(self.current+offsets[event.keysym])
            return "break"
        if self.rows and event.keysym in ("space", "Return"):
            self._activate("monitor" if event.keysym == "space" else "overlay")
            return "break"

    def _activate(self, field):
        item = self.rows[self.current]
        if isinstance(item, str):
            self.closed.symmetric_difference_update({item})
            self._flatten()
        elif field in ("overlay", "monitor"):
            self.toggle(item, field)

    def _clip(self, text, face, width):
        if face.measure(text) <= width:
            return text
        low, high = 0, len(text)
        while low < high:
            mid = (low+high+1)//2
            if face.measure(text[:mid]+"…") <= width:
                low = mid
            else:
                high = mid-1
        return text[:low]+"…"

    def _check(self, x, y, checked, primary):
        s = self.scale
        r = round(7*s)
        bg = (P["accent"] if primary else "#40546B") if checked else P["recessed"]
        border = bg if checked else "#5C6F85"
        self.body.create_polygon(rounded_rect(x-r,y-r,x+r,y+r,3*s), fill=bg, outline=border,
                                 width=max(1,round(s)))
        if checked:
            self.body.create_line(x-3.6*s,y, x-1.0*s,y+2.8*s, x+4*s,y-3*s,
                                  width=round(1.7*s), capstyle="round", joinstyle="round",
                                  fill=P["accent_fg"] if primary else P["text"])

    def _draw(self):
        canvas, s = self.body, self.scale
        self._hide_tip()
        self.cells.clear()
        self.shortened.clear()
        self.hover = self.pressed = None
        if not canvas.winfo_ismapped():
            return
        canvas.delete("all")
        count, w = len(self.rows), canvas.winfo_width()
        if not count:
            self.scroll.set(0,1)
            canvas.create_text(w//2, canvas.winfo_height()//2, text=self.empty, justify="center",
                               fill=P["text_sub"], font=self.normal, width=w-round(32*s))
            return
        self.scroll.set(self.top/count, min(1, (self.top+self.capacity)/count))
        for index in range(self.top, min(count, self.top+self.capacity)):
            row = self.rows[index]
            top = round((index-self.top)*self.size)
            bottom = round((index-self.top+1)*self.size)
            y = (top+bottom)//2
            canvas.create_rectangle(0, top, w, bottom, outline="", tags=f"bg{index}")
            canvas.create_rectangle(0, top, round(2*s), bottom, outline="", fill=P["accent"], tags=f"focus{index}")
            self._highlight(index)
            left = 27*s
            if isinstance(row, str):
                x = 14*s
                points = ((x-2*s,y-4*s,x+2*s,y,x-2*s,y+4*s) if row in self.closed else
                          (x-4*s,y-2*s,x,y+2*s,x+4*s,y-2*s))
                canvas.create_line(*points, width=round(1.4*s), fill=P["text_sub"], capstyle="round")
                label = self._clip(row,self.bold,w-left-100*s)
                if label != row:
                    self.shortened.add(index)
                canvas.create_text(left,y, text=label, font=self.bold, anchor="w", fill="#B5CBDF")
                items = self.groups[row]
                canvas.create_text(w-12*s,y, text=f"已选 {sum(m.shown for m in items)} / {len(items)}",
                                   font=self.caption, anchor="e", fill=P["text_sub"])
            else:
                title = self._clip(row.title,self.normal,self.value_x-self.value_width-left-8*s)
                if title != row.title:
                    self.shortened.add(index)
                canvas.create_text(left, y, text=title, font=self.normal, anchor="w",
                                   fill=P["text"] if row.monitored else P["text_sub"])
                label = canvas.create_text(self.value_x,y, anchor="e", font=self.normal, fill=P["text_sub"])
                self.cells[row.ident] = (row,label,None)
                self._check(self.monitor_x,y,row.monitored,False)
                self._check(self.display_x,y,row.shown,True)
        self.refresh_values()

    def refresh_values(self):
        for ident, (row,label,previous) in self.cells.items():
            value = self.value(row) if row.monitored else "—"
            if value != previous:
                text = self._clip(value,self.normal,self.value_width)
                self.body.itemconfigure(label, text=text)
                self.cells[ident] = (row,label,value)
