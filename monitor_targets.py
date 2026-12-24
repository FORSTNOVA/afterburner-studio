import winreg

from exe_name import validate_exe


DEFAULT_TARGETS = ("YuanShen.exe", "StarRail.exe")
REGISTRY_KEY = r"Software\AfterburnerStudio\MonitorTargets"


def unique_names(names):
    unique = {}
    for name in names:
        validate_exe(name)
        unique.setdefault(name.casefold(), name)
    return tuple(unique.values())


def monitor_targets(add=()):
    """Each executable has its own value so concurrent additions are independent."""
    names = unique_names(add)
    if names:
        with winreg.CreateKeyEx(winreg.HKEY_CURRENT_USER, REGISTRY_KEY, 0, winreg.KEY_SET_VALUE) as key:
            for name in names:
                winreg.SetValueEx(key, name, 0, winreg.REG_SZ, name)
    try:
        key = winreg.OpenKey(winreg.HKEY_CURRENT_USER, REGISTRY_KEY)
    except FileNotFoundError:
        if names:
            raise
        return DEFAULT_TARGETS
    with key:
        saved = [winreg.EnumValue(key, i)[1] for i in range(winreg.QueryInfoKey(key)[1])]
    return unique_names((*DEFAULT_TARGETS, *saved))
