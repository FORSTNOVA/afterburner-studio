"""One Task Scheduler logon task per Windows account. No resident helper."""
from dataclasses import dataclass
import json
import os
from pathlib import Path
import re
import subprocess
import sys


@dataclass(frozen=True)
class Startup:
    enabled: bool
    slot: int | None
    path: Path | None

    def check_path(self):
        if self.path != Path(sys.executable):
            raise RuntimeError("自启任务指向其他程序路径，请重新保存启动设置")


def startup_slot(args):
    if args == ["--startup"]:
        return None
    if len(args) == 2 and args[0] == "--startup" and re.fullmatch("[1-5]", args[1]):
        return int(args[1])
    raise ValueError("自启参数应为 --startup 或 --startup 后跟档位 1 至 5")


# Windows can persist a logon trigger as DOMAIN\user even when given a SID.
# Resolve each field independently. An empty trigger would match any user.
_TASK_VALIDATION = r"""
function Stop-StudioTask([string]$reason) {
    [Console]::Error.WriteLine($reason)
    exit 1
}
function Assert-StudioUser([string]$identity, [string]$field) {
    if ([string]::IsNullOrWhiteSpace($identity)) {
        Stop-StudioTask "$($field)未指定账户"
    }
    if ($identity -match '^S-\d+(?:-\d+)+$') {
        $resolved = $identity
    } else {
        try {
            $account = [Security.Principal.NTAccount]::new($identity)
            $resolved = $account.Translate([Security.Principal.SecurityIdentifier]).Value
        } catch [Security.Principal.IdentityNotMappedException] {
            Stop-StudioTask "$($field)的账户无法解析"
        }
    }
    if ($resolved -ne $sid) {
        Stop-StudioTask "$($field)的账户与当前 Windows 账户不一致"
    }
}
function Assert-StudioDefinition($def) {
    if ($def.RegistrationInfo.Source -cne $source) {
        Stop-StudioTask '同名任务不属于 Afterburner Studio'
    }
    if ($def.Actions.Count -ne 1 -or $def.Actions.Item(1).Type -ne 0) {
        Stop-StudioTask '自启任务必须只有一个启动程序操作'
    }
    if ($def.Triggers.Count -ne 1 -or $def.Triggers.Item(1).Type -ne 9) {
        Stop-StudioTask '自启任务必须只有一个登录触发器'
    }
    $xml = [xml]$def.XmlText
    Assert-StudioUser $xml.Task.Principals.Principal.UserId '自启任务'
    Assert-StudioUser $xml.Task.Triggers.LogonTrigger.UserId '登录触发器'
    if ($def.Principal.LogonType -ne 3 -or $def.Principal.RunLevel -ne 1) {
        Stop-StudioTask '自启任务的登录类型或运行权限不符合要求'
    }
}
"""


# Pass the absolute executable path as data, never interpolate it into a shell command.
# The COM API gives a specific error for a missing task, including on localized systems.
_SCRIPT = _TASK_VALIDATION + r"""
$ErrorActionPreference = 'Stop'
[Console]::OutputEncoding = [Text.UTF8Encoding]::new($false)
$service = New-Object -ComObject Schedule.Service
$service.Connect()
$folder = $service.GetFolder('\')
$sid = [Security.Principal.WindowsIdentity]::GetCurrent().User.Value
$name = 'Afterburner Studio - ' + $sid
$source = 'AfterburnerStudio.Logon'
function Read-StudioTask {
    try {
        $item = $folder.GetTask($name)
    } catch [System.IO.FileNotFoundException] {
        return $null
    }
    Assert-StudioDefinition $item.Definition
    return $item
}
$task = Read-StudioTask
if ($env:STUDIO_OPERATION -eq 'remove') {
    if ($null -ne $task) { $folder.DeleteTask($name, 0) }
} elseif ($env:STUDIO_OPERATION -eq 'save') {
    $def = $service.NewTask(0)
    $def.RegistrationInfo.Source = $source
    $def.RegistrationInfo.Description = 'Afterburner Studio - start in the notification area at sign-in'
    $def.Principal.UserId = $sid
    $def.Principal.LogonType = 3
    $def.Principal.RunLevel = 1
    $trigger = $def.Triggers.Create(9)
    $trigger.UserId = $sid
    $trigger.Delay = 'PT10S'
    $def.Settings.MultipleInstances = 2
    $def.Settings.ExecutionTimeLimit = 'PT0S'
    $def.Settings.DisallowStartIfOnBatteries = $false
    $def.Settings.StopIfGoingOnBatteries = $false
    $action = $def.Actions.Create(0)
    $action.Path = $env:STUDIO_EXE
    $action.Arguments = $env:STUDIO_ARGS
    $action.WorkingDirectory = [IO.Path]::GetDirectoryName($action.Path)
    $flag = if ($null -eq $task) { 2 } else { 4 }
    $null = $folder.RegisterTaskDefinition($name, $def, $flag, $sid, $null, 3)
}
if ($env:STUDIO_OPERATION -ne 'query') { $task = Read-StudioTask }
if ($null -eq $task) {
    Write-Output 'null'
} else {
    $def = $task.Definition
    $act = $def.Actions.Item(1)
    @{enabled=($task.Enabled -and $def.Triggers.Item(1).Enabled)
      path=$act.Path; arguments=$act.Arguments} | ConvertTo-Json -Compress
}
"""


def _run(operation, arguments=""):
    shell = Path(os.environ["SystemRoot"]) / "System32/WindowsPowerShell/v1.0/powershell.exe"
    result = subprocess.run(
        [shell, "-NoProfile", "-NonInteractive", "-Command", _SCRIPT],
        env=dict(os.environ, STUDIO_OPERATION=operation, STUDIO_EXE=sys.executable, STUDIO_ARGS=arguments),
        capture_output=True, creationflags=subprocess.CREATE_NO_WINDOW, timeout=15,
    )
    if result.returncode:
        action = {"query": "读取", "save": "保存", "remove": "删除"}[operation]
        raise RuntimeError(f"{action} Windows 自启任务失败\n{result.stderr.decode('utf8', errors='replace').strip()}")
    data = json.loads(result.stdout)
    if data is None:
        return Startup(False, None, None)
    if (not isinstance(data, dict) or type(data.get("enabled")) is not bool
            or not isinstance(data.get("path"), str) or not isinstance(data.get("arguments"), str)):
        raise ValueError("Windows 返回的自启任务信息无效")
    return Startup(data["enabled"], startup_slot(data["arguments"].split()), Path(data["path"]))


def query():
    return _run("query")


def configure(enabled, slot):
    if not getattr(sys, "frozen", False):
        raise RuntimeError("请使用正式 EXE 设置开机自启，避免把开发环境注册为启动项")
    if not enabled:
        result = _run("remove")
        if result.path is not None:
            raise RuntimeError("启动任务删除后仍存在，请检查 Windows 任务计划程序")
        return result
    args = "--startup" if slot is None else f"--startup {slot}"
    startup_slot(args.split())
    result = _run("save", args)
    result.check_path()
    if not result.enabled or result.slot != slot:
        raise RuntimeError("Windows 登录任务读回与启动设置不一致")
    return result
