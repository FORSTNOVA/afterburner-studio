from dataclasses import dataclass, replace
import json
import winreg


METRICS = {
    "fps": "帧率", "ms": "帧时间", "low": "1% Low（30 秒）",
    "gpu": "GPU 占用", "temp": "GPU 温度", "power": "GPU 功耗", "clock": "GPU 核心频率",
    "voltage": "GPU 核心电压",
    "memclock": "显存频率", "vram": "整卡显存", "cpu": "整机 CPU 占用", "ram": "系统内存", "game": "游戏私有工作集",
}
REGISTRY_KEY = r"Software\AfterburnerStudio"

POWER_MODES = {"low": "低内存 · NVAPI 估算", "exact": "精确 · NVML"}


def toggle_metric(options, key, field):
    """Every value chosen for the overlay must also be collected."""
    if field == "monitor":
        monitored = options.monitored ^ {key}
        return replace(options, monitored=monitored, overlay=options.overlay & monitored)
    if field == "overlay":
        overlay = options.overlay ^ {key}
        return replace(options, monitored=options.monitored | overlay, overlay=overlay)
    raise ValueError(f"未知的监控选项 {field}")


def load_power_mode():
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, REGISTRY_KEY) as key:
            mode, kind = winreg.QueryValueEx(key, "GpuPowerMode")
    except FileNotFoundError:
        return "low"
    if kind != winreg.REG_SZ or mode not in POWER_MODES:
        raise ValueError("GPU 功耗模式无效")
    return mode


def save_power_mode(mode):
    if mode not in POWER_MODES:
        raise ValueError("GPU 功耗模式无效")
    with winreg.CreateKeyEx(winreg.HKEY_CURRENT_USER, REGISTRY_KEY, 0, winreg.KEY_SET_VALUE) as key:
        winreg.SetValueEx(key, "GpuPowerMode", 0, winreg.REG_SZ, mode)


@dataclass(frozen=True)
class MonitorOptions:
    monitored: frozenset
    overlay: frozenset
    show_overlay: bool

    @classmethod
    def load(cls):
        try:
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, REGISTRY_KEY) as key:
                raw, kind = winreg.QueryValueEx(key, "MonitorOptions")
        except FileNotFoundError:
            return cls(frozenset(METRICS), frozenset(METRICS), True)
        if kind != winreg.REG_SZ:
            raise ValueError("监控选项的注册表类型无效")
        data = json.loads(raw)
        if (not isinstance(data, dict) or set(data) != {"monitored", "overlay", "show_overlay"}
                or type(data["show_overlay"]) is not bool):
            raise ValueError("保存的监控选项格式无效")
        for items in (data["monitored"], data["overlay"]):
            if not isinstance(items, list) or not all(isinstance(k, str) and k in METRICS for k in items):
                raise ValueError("保存的监控指标无效")
        enabled, shown = frozenset(data["monitored"]), frozenset(data["overlay"])
        if not shown <= enabled:
            raise ValueError("保存的叠层选项包含未监控的指标")
        return cls(enabled, shown, data["show_overlay"])

    def save(self):
        data = dict(monitored=sorted(self.monitored), overlay=sorted(self.overlay), show_overlay=self.show_overlay)
        with winreg.CreateKeyEx(winreg.HKEY_CURRENT_USER, REGISTRY_KEY, 0, winreg.KEY_SET_VALUE) as key:
            winreg.SetValueEx(key, "MonitorOptions", 0, winreg.REG_SZ, json.dumps(data))

@dataclass(frozen=True)
class SourceOptions:
    enabled: bool
    monitored: frozenset
    overlay: frozenset

    @classmethod
    def load(cls, source, defaults=None):
        try:
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, REGISTRY_KEY) as key:
                raw, kind = winreg.QueryValueEx(key, f"ExternalSensors.{source}")
        except FileNotFoundError:
            return defaults if defaults is not None else cls(False, frozenset(), frozenset())
        if kind != winreg.REG_SZ:
            raise ValueError(f"{source} 选项注册表类型错误")
        obj = json.loads(raw)
        if (not isinstance(obj, dict) or obj.keys() != {"enabled", "monitored", "overlay"}
                or type(obj["enabled"]) is not bool):
            raise ValueError(f"{source} 选项格式无效")
        for field in ("monitored", "overlay"):
            if not isinstance(obj[field], list) or not all(isinstance(k, str) and k for k in obj[field]):
                raise ValueError(f"{source} 传感器 ID 无效")
        monitored, shown = frozenset(obj["monitored"]), frozenset(obj["overlay"])
        if not shown <= monitored:
            raise ValueError(f"{source} 叠层包含未监控项目")
        return cls(obj["enabled"], monitored, shown)

    def save(self, source):
        data = dict(enabled=self.enabled, monitored=sorted(self.monitored), overlay=sorted(self.overlay))
        with winreg.CreateKeyEx(winreg.HKEY_CURRENT_USER, REGISTRY_KEY, 0, winreg.KEY_SET_VALUE) as key:
            winreg.SetValueEx(key, f"ExternalSensors.{source}", 0, winreg.REG_SZ, json.dumps(data))
