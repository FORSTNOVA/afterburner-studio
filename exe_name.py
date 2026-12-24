import os
import re


def validate_exe(exe):
    if (not isinstance(exe, str) or not re.fullmatch(r"[\w()-][\w ().-]*\.(?i:exe)", exe)
            or ".." in exe or os.path.isreserved(exe)
            or exe.casefold() in {"global.exe", "config.exe"}
            or len((exe + ".cfg").encode("utf-16-le")) > 510):
        raise ValueError(f"进程名无效，请只填写安全的 .exe 文件名：{exe!r}")
