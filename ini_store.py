"""Line-preserving editor for Afterburner and RTSS Windows profiles."""
import re
from pathlib import Path


PAIR = re.compile(r"([ \t]*([^;#=\s][^=]*?)[ \t]*=(?:[ \t]*(?![ \t;#])|))([^\r\n]*?)([ \t]+[;#][^\r\n]*|[ \t]*)(\r\n|\r|\n)?")


class Ini:
    def __init__(self, path):
        self.path = Path(path)
        self.original = self.path.read_bytes()
        self.bom, self.encoding = b"", "mbcs"
        for bom, encoding in ((b"\xef\xbb\xbf", "utf-8"), (b"\xff\xfe", "utf-16-le"), (b"\xfe\xff", "utf-16-be")):
            if self.original.startswith(bom):
                self.bom, self.encoding = bom, encoding
                break
        body = self.original[len(self.bom):]
        self.lines = body.decode(self.encoding, errors="surrogateescape").splitlines(True)
        self.newline = next((m[0] for line in self.lines if (m := re.search(r"\r\n|\r|\n", line))), "\r\n")
        self.index()

    def index(self):
        self.sections = {}
        self.ends = {}
        section = None
        for i, line in enumerate(self.lines):
            header = re.fullmatch(r"\s*\[([^\]]+)\][ \t]*(?:[;#].*)?\s*", line)
            if header:
                if section is not None:
                    self.ends[section] = i
                section = header[1]
                if section in self.sections:
                    raise ValueError(f"{self.path.name} 存在重复节区 [{section}]")
                self.sections[section] = {}
            elif section is not None and (pair := PAIR.fullmatch(line)):
                key = pair[2]
                if key in self.sections[section]:
                    raise ValueError(f"{self.path.name} [{section}] 存在重复键 {key}")
                self.sections[section][key] = (i, pair)
        if section is not None:
            self.ends[section] = len(self.lines)

    def get(self, section, key):
        record = self.sections[section].get(key)
        return record[1][3] if record else None

    def append_section(self, section):
        if self.lines and not self.lines[-1].endswith(("\r", "\n")):
            self.lines[-1] += self.newline
        self.lines.append(f"[{section}]{self.newline}")
        self.index()

    def set(self, section, key, value):
        record = self.sections[section].get(key)
        if record:
            i, pair = record
            self.lines[i] = pair[1] + value + pair[4] + (pair[5] or "")
            self.sections[section][key] = (i, PAIR.fullmatch(self.lines[i]))
        else:
            i = self.ends[section]
            if not self.lines[i - 1].endswith(("\r", "\n")):
                self.lines[i - 1] += self.newline
            self.lines.insert(i, f"{key}={value}{self.newline}")
            self.index()

    def bytes(self):
        return self.bom + "".join(self.lines).encode(self.encoding, errors="surrogateescape")


def hex_value(value, pattern):
    if not isinstance(value, str) or not re.fullmatch(pattern, value):
        raise ValueError(f"颜色格式无效 {value!r}")
    return value.upper()


def ab_color(value, order):
    # COLORREF uses BBGGRR. RGB producers use RRGGBB. Bytes alone cannot
    # distinguish them, so the order is explicit for both read and write.
    if order not in ("bgr", "rgb"):
        raise ValueError("Afterburner 字节序应为 bgr 或 rgb")
    reverse = order == "bgr"
    web = value.startswith("#")
    rgb = (hex_value(value, r"#[0-9a-fA-F]{6}")[1:] if web else
           hex_value(value, r"[0-9a-fA-F]{6}[hH]")[:-1])
    if reverse:
        rgb = rgb[4:] + rgb[2:4] + rgb[:2]
    return rgb + "h" if web else "#" + rgb


def rtss_read(value):
    return "#" + hex_value(value, r"[0-9a-fA-F]{8}")[2:]


def rtss_write(value, original):
    alpha = hex_value(original, r"[0-9a-fA-F]{8}")[:2] if original is not None else "00"
    return alpha + hex_value(value, r"#[0-9a-fA-F]{6}")[1:]
