"""Searchable descriptions of the metrics available to the selected sources."""
from dataclasses import dataclass
import re

from external_sensors import READERS
from monitor_options import METRICS


ALL = "全部来源"
BUILTIN = "内置"
CORE_LOAD = "逐核心占用"
CORE_TEMP = "逐核心温度"
FRAMES = "帧率与帧时间"
SOURCES = (ALL, BUILTIN, *READERS)
BUILTIN_GROUPS = {
    FRAMES: ("fps", "low", "ms"),
    "GPU": ("gpu", "temp", "power", "voltage", "clock", "memclock", "vram"),
    "CPU": ("cpu",),
    "内存": ("ram", "game"),
}
SEARCH_NAMES = {
    "fps": "帧数",
    "ms": "帧耗时",
    "low": "1% 低帧",
    "vram": "显存占用",
    "ram": "内存占用",
    "game": "游戏内存",
}
AIDA_GROUPS = {"temp": "温度", "fan": "风扇", "volt": "电压", "pwr": "功耗", "curr": "电流"}


@dataclass(frozen=True, slots=True)
class Metric:
    source: str
    key: str
    group: str
    title: str
    aliases: str
    monitored: bool
    shown: bool

    @property
    def ident(self):
        return f"{self.source}/{self.key}" if self.source else self.key


def cpu_metrics(cpu):
    for key, title in cpu.labels.items():
        group = "CPU"
        if key.startswith("core."):
            group = CORE_LOAD if key in cpu.load_keys else CORE_TEMP
        aliases = "CPU " + title.removeprefix("封装") + " 处理器 " + cpu.overlay_labels[key]
        yield Metric(cpu.name, key, group, title, aliases,
                     key in cpu.options.monitored, key in cpu.options.overlay)


def catalogue(options, sensors, osd_labels):
    """Only the source-local keys are used for persistence, including duplicate device labels."""
    cpu = sensors.cpu
    for group, keys in BUILTIN_GROUPS.items():
        for key in keys:
            aliases = osd_labels[key]
            if key in SEARCH_NAMES:
                aliases += " " + SEARCH_NAMES[key]
            if group == "GPU":
                aliases += " 显卡" + METRICS[key].removeprefix("GPU ")
            if group == "CPU":
                aliases += " 处理器"
            yield Metric("", key, group, METRICS[key], aliases,
                         key in options.monitored, key in options.overlay)
        if group == "CPU" and cpu.supported and cpu.options.enabled:
            yield from cpu_metrics(cpu)
    for name in READERS:
        source = sensors.sources[name]
        for key, reading in source.readings.items():
            group = reading.group
            if name == "AIDA64" and group in AIDA_GROUPS:
                group = AIDA_GROUPS[group]
            yield Metric(name, key, f"{name} · {group}", reading.label, reading.group,
                         key in source.options.monitored, key in source.options.overlay)


def groups_for(items, source, scope, query):
    terms = query.casefold().split()
    # English words start at a word boundary. RAM must not match Framerate or VRAM.
    patterns = [re.compile((r"(?<![a-z])" if "a" <= term[0] <= "z" else "") + re.escape(term))
                for term in terms]
    groups = {}
    for item in items:
        origin = item.source if item.source in READERS else BUILTIN
        if source != ALL and origin != source:
            continue
        if (scope == "monitor" and not item.monitored) or (scope == "overlay" and not item.shown):
            continue
        if patterns:
            group = "帧" if item.group == FRAMES else item.group
            text = f"{origin} {item.title} {group} {item.key} {item.aliases}".casefold()
            if not all(term.search(text) or term.search(text.replace(" ", "")) for term in patterns):
                continue
        groups.setdefault(item.group, []).append(item)
    return groups
