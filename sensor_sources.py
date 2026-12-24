"""Sensor lifecycle shared by the overlay and the optional settings page."""
from collections import Counter
from dataclasses import replace

from external_sensors import READERS
from intel_sensors import IntelCpuSource
from monitor_options import SourceOptions


class SensorSource:
    def __init__(self, name):
        self.name = name
        self.options = SourceOptions.load(name)
        self.readings = {}
        self.status = "等待连接" if self.options.enabled else "未启用"

    def poll(self, now):
        try:
            self.readings = READERS[self.name]()
        except FileNotFoundError:
            hint = ("在 AIDA64「硬件监控 → 外部应用程序」启用共享内存并选择项目"
                    if self.name == "AIDA64" else "打开 HWiNFO 传感器窗口并启用 Shared Memory Support")
            self.status = f"未连接 · {hint}"
        except (OSError, ValueError) as exc:
            self.status = f"读取失败 · {exc}"
        else:
            self.status = f"已连接 · {len(self.readings)} 项"
            return
        self.readings = {}


class SensorSources:
    def __init__(self):
        self.cpu = IntelCpuSource()
        self.sources = {self.cpu.name: self.cpu, **{s: SensorSource(s) for s in READERS}}
        self.next_poll = 0

    def set_enabled(self, source, enabled):
        options = replace(source.options, enabled=enabled)
        options.save(source.name)
        source.options = options
        if source is self.cpu:
            self.cpu.close()
        source.readings = {}
        source.status = ("等待采样" if source is self.cpu else "等待连接") if enabled else "未启用"
        self.next_poll = 0

    def poll(self, now):
        self.next_poll = now + 1
        for source in self.sources.values():
            if source.options.enabled:
                source.poll(now)

    def overlay_data(self):
        labels, values = {}, {}
        for source in self.sources.values():
            selected = sorted(source.options.overlay & source.readings.keys())
            duplicates = Counter(source.readings[key].label for key in selected)
            for key in selected:
                reading = source.readings[key]
                ident = f"{source.name}/{key}"
                label = reading.label
                if duplicates[label] > 1:
                    label += f" · {reading.group}"
                labels[ident] = self.cpu.overlay_labels[key] if source is self.cpu else label
                values[ident] = reading.value
        counts = Counter(labels.values())
        for ident, label in labels.items():
            source = ident.split("/", 1)[0]
            if counts[label] > 1 and source != self.cpu.name:
                labels[ident] = f"{label} ({source})"
        return labels, values
