"""Shared colours and geometry for the native desktop UI."""
import math


PALETTE = {
    "bg": "#0F141B",
    "surface": "#161D27",
    "recessed": "#111720",
    "hover": "#1F2A3A",
    "active": "#273549",
    "border": "#273345",
    "divider": "#1F2937",
    "text": "#E6ECF5",
    "text_sub": "#9AA8BC",
    "text_muted": "#728299",
    "accent": "#2DD4BF",
    "accent_bg": "#1FA89A",
    "accent_hover": "#26C2B2",
    "accent_press": "#188C80",
    "accent_fg": "#071316",
    "entry_sel": "#1F4B52",
}


def rounded_rect(x1, y1, x2, y2, r, steps=5):
    r = max(0.0, min(float(r), (x2 - x1) / 2.0, (y2 - y1) / 2.0))
    if r <= 0:
        return [x1, y1, x2, y1, x2, y2, x1, y2]
    pts = []
    corners = (
        (x2 - r, y1 + r, -math.pi / 2.0, 0.0),
        (x2 - r, y2 - r, 0.0, math.pi / 2.0),
        (x1 + r, y2 - r, math.pi / 2.0, math.pi),
        (x1 + r, y1 + r, math.pi, 3.0 * math.pi / 2.0),
    )
    for cx, cy, start, end in corners:
        for i in range(steps + 1):
            angle = start + (end - start) * i / steps
            pts.extend((cx + r * math.cos(angle), cy + r * math.sin(angle)))
    return pts
