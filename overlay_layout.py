from dataclasses import dataclass, field
import json
import ctypes as c
from pathlib import Path
import re
import tkinter as tk
from tkinter import ttk, font
import winreg

import monitor_options


ANCHORS = ("左上", "右上", "左下", "右下")


def register_overlay_fonts():
    paths = [Path(__file__).resolve().parent / "vendor/SourceCodePro/SourceCodePro-Bold.ttf"]
    try:
        key = winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\Unwinder\RTSS", 0,
                             winreg.KEY_READ | winreg.KEY_WOW64_32KEY)
    except FileNotFoundError:
        pass  # RTSS is an optional local font source.
    else:
        with key:
            folder, _ = winreg.QueryValueEx(key,"InstallDir")
        unispace = Path(folder) / "Fonts/unispace bd.ttf"
        if unispace.is_file():
            paths.append(unispace)
    for path in paths:
        if not c.windll.gdi32.AddFontResourceExW(str(path), 0x10, None):
            raise OSError(f"加载叠层字体失败：{path}")


@dataclass(frozen=True)
class Placement:
    anchor: str = "左上"
    x: int = 16
    y: int = 16
    order: tuple = ()
    family: str = "Consolas"
    size: int = 12
    color: str = ""
    overrides: dict = field(default_factory=dict)

    def __post_init__(self):
        if self.anchor not in ANCHORS or any(type(v) != int or not 0 <= v <= 8192 for v in (self.x,self.y)):
            raise ValueError("叠层位置无效，边距范围为 0–8192 像素")
        if not all(isinstance(k,str) and k for k in self.order) or len(set(self.order)) != len(self.order):
            raise ValueError("叠层排序包含无效或重复指标")
        if not isinstance(self.family,str) or not self.family.strip() or type(self.size)!=int or not 8<=self.size<=32:
            raise ValueError("请选择字体，并将基准字号设为 8–32 像素")
        if self.color and (not re.fullmatch(r"#[0-9a-fA-F]{6}",self.color) or self.color.lower()=="#010203"):
            raise ValueError("请选择可见文字颜色，格式为 #RRGGBB")
        if not isinstance(self.overrides,dict):
            raise ValueError("单项样式格式无效")
        for key,style in self.overrides.items():
            if (not isinstance(key,str) or not key or not isinstance(style,dict) or not style
                    or style.keys()-{"family","size","color"}):
                raise ValueError("单项样式包含无效字段")
            if "family" in style and (not isinstance(style["family"],str) or not style["family"].strip()):
                raise ValueError("单项字体无效")
            if "size" in style and (type(style["size"])!=int or not 8<=style["size"]<=32):
                raise ValueError("单项基准字号范围为 8–32 像素")
            if "color" in style and (not isinstance(style["color"],str) or not re.fullmatch("#[0-9a-fA-F]{6}",style["color"])
                                     or style["color"].lower()=="#010203"):
                raise ValueError("单项文字颜色必须为可见的 #RRGGBB")

    @classmethod
    def load(cls):
        try:
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER,monitor_options.REGISTRY_KEY) as key:
                raw, kind = winreg.QueryValueEx(key,"OverlayLayout")
        except FileNotFoundError:
            return cls()
        if kind!=winreg.REG_SZ:
            raise ValueError("叠层布局类型无效")
        data = json.loads(raw)
        if (not isinstance(data,dict) or data.keys() not in ({"anchor","x","y","order"},
                {"anchor","x","y","order","family","size","color"},
                {"anchor","x","y","order","family","size","color","overrides"})
                or not isinstance(data["order"],list)):
            raise ValueError("叠层布局格式无效")
        data["order"] = tuple(data["order"])
        return cls(**data)

    def save(self):
        with winreg.CreateKeyEx(winreg.HKEY_CURRENT_USER,monitor_options.REGISTRY_KEY,0,winreg.KEY_SET_VALUE) as key:
            winreg.SetValueEx(key,"OverlayLayout",0,winreg.REG_SZ,json.dumps(vars(self),ensure_ascii=False))

    def position(self, x, y, client, width, height):
        room_x,room_y = max(0,client[0]-width),max(0,client[1]-height)
        dx,dy = min(self.x,room_x),min(self.y,room_y)
        return (x+(room_x-dx if self.anchor.startswith("右") else dx),
                y+(room_y-dy if self.anchor.endswith("下") else dy))

    def ordered(self, labels):
        return {k:labels[k] for k in dict.fromkeys((*self.order,*labels)) if k in labels}


def edit_layout(app):
    from tkinter import colorchooser

    families = sorted({f for f in font.families(app.root) if not f.startswith("@")}, key=str.casefold)
    window = tk.Toplevel(app.root)
    window.title("叠层布局")
    window.transient(app.root)
    window.grab_set()
    body=ttk.Frame(window,style="Card.TFrame",padding=14)
    body.pack(fill="both",expand=True)
    pos=app.placement
    anchor,x,y=(tk.StringVar(value=v) for v in (pos.anchor,pos.x,pos.y))
    family,size,color=(tk.StringVar(value=v) for v in (pos.family,pos.size,pos.color))
    line=app.row(body)
    for title,var in (("位置",anchor),("水平边距 px",x),("垂直边距 px",y)):
        ttk.Label(line,text=title,style="Card.TLabel").pack(side="left",padx=4)
        widget=(ttk.Combobox(line,textvariable=var,values=ANCHORS,width=5,state="readonly") if var is anchor
                else ttk.Entry(line,textvariable=var,width=6))
        widget.pack(side="left")
    line=app.row(body,pady=(8,0))
    ttk.Label(line,text="字体",style="Card.TLabel").pack(side="left",padx=4)
    ttk.Combobox(line,textvariable=family,values=families,width=24,state="readonly").pack(side="left")
    ttk.Label(line,text="基准字号 px",style="Card.TLabel").pack(side="left",padx=4)
    ttk.Spinbox(line,from_=8,to=32,textvariable=size,width=4).pack(side="left")
    line=app.row(body,pady=(8,0))
    ttk.Label(line,text="文字颜色",style="Card.TLabel").pack(side="left",padx=4)
    ttk.Entry(line,textvariable=color,width=10).pack(side="left",padx=4)
    def choose_color():
        _,rgb=colorchooser.askcolor(color.get() or "#FFFFFF",parent=window)
        if rgb:
            color.set(rgb)
    app.button(line,"选色",choose_color)
    app.button(line,"按指标配色",lambda:color.set(""))
    ttk.Label(body,text="已选叠层指标",style="CardTitle.TLabel").pack(anchor="w",pady=(10,4))
    frame=app.row(body)
    listing=tk.Listbox(frame,height=10,width=45,exportselection=False,bg="#111720",fg="#E6ECF5",
                       selectbackground="#1F4B52",activestyle="none")
    bar=ttk.Scrollbar(frame,command=listing.yview)
    listing.configure(yscrollcommand=bar.set)
    bar.pack(side="right",fill="y")
    listing.pack(fill="both",expand=True)
    labels=app.overlay_labels()
    ids=list(pos.ordered(labels))
    overrides=dict(pos.overrides)
    custom=bool(pos.order)
    def draw():
        listing.delete(0,"end")
        for k in ids:
            listing.insert("end",labels[k]+("  · 自定义" if k in overrides else ""))
    def edit_item():
        if not listing.curselection():
            raise ValueError("请先选择一个叠层指标")
        index,=listing.curselection()
        key=ids[index]
        current=overrides.get(key,{})
        dialog=tk.Toplevel(window)
        dialog.title(labels[key]+" · 单项样式")
        dialog.transient(window)
        dialog.grab_set()
        panel=ttk.Frame(dialog,style="Card.TFrame",padding=12)
        panel.pack(fill="both",expand=True)
        inherit="继承统一设置"
        face=tk.StringVar(value=current.get("family",inherit))
        pixels=tk.StringVar(value=str(current.get("size",inherit)))
        ink=tk.StringVar(value=current.get("color",""))
        for title,var,choices,width in (("字体",face,families,26),("基准字号 px",pixels,range(8,33),15)):
            line=app.row(panel)
            ttk.Label(line,text=title,style="Card.TLabel",width=14).pack(side="left")
            ttk.Combobox(line,textvariable=var,values=(inherit,*choices),width=width,state="readonly").pack(side="left")
        line=app.row(panel)
        ttk.Label(line,text="颜色（空白继承）",style="Card.TLabel").pack(side="left")
        ttk.Entry(line,textvariable=ink,width=11).pack(side="left",padx=4)
        def pick():
            _,rgb=colorchooser.askcolor(ink.get() or color.get() or "#FFFFFF",parent=dialog)
            if rgb:
                ink.set(rgb)
        app.button(line,"选色",pick)
        def close():
            dialog.destroy()
            window.grab_set()
        def accept():
            style={}
            if face.get()!=inherit:
                style["family"]=face.get()
            if pixels.get()!=inherit:
                style["size"]=int(pixels.get())
            if ink.get().strip():
                style["color"]=ink.get().strip()
            if style:
                Placement(overrides={key:style})
                overrides[key]=style
            else:
                overrides.pop(key,None)
            draw()
            listing.selection_set(index)
            close()
        line=app.row(panel,pady=(8,0))
        def inherit_all():
            face.set(inherit)
            pixels.set(inherit)
            ink.set("")
        app.button(line,"全部继承",inherit_all)
        app.button(line,"确定",accept)
        dialog.protocol("WM_DELETE_WINDOW",close)
    def move(step):
        nonlocal custom
        if listing.curselection():
            i,=listing.curselection()
            j=i+step
            if 0<=j<len(ids):
                ids[i],ids[j]=ids[j],ids[i]
                custom=True
                draw()
                listing.selection_set(j)
                listing.see(j)
    def reset():
        nonlocal custom
        anchor.set("左上")
        x.set(16)
        y.set(16)
        family.set("Consolas")
        size.set(12)
        color.set("")
        overrides.clear()
        ids[:]=labels
        custom=False
        draw()
    def save():
        order=tuple(ids)+tuple(k for k in pos.order if k not in labels) if custom else ()
        new=Placement(anchor.get(),int(x.get()),int(y.get()),order,family.get(),int(size.get()),color.get().strip(),overrides)
        if new.family not in families:
            raise ValueError(f"字体不可用：{new.family}")
        new.save()
        app.placement=new
        app.layout_overlay()
        window.destroy()
    draw()
    line=app.row(body,pady=(8,0))
    for title,command in (("单项样式…",edit_item),("上移",lambda:move(-1)),("下移",lambda:move(1)),("恢复默认",reset),("应用",save)):
        app.button(line,title,command)
