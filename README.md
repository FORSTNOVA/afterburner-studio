# Afterburner Studio

适用于 Windows x64 和 NVIDIA 显卡的中文桌面工具。可按游戏限帧，在游戏窗口上显示性能数据，记录整段游戏的性能曲线，也可查看和调整显卡参数。独立版无需启动 MSI Afterburner 或 RTSS。

**[下载 AfterburnerStudio.exe](https://github.com/FORSTNOVA/afterburner-studio/releases/latest/download/AfterburnerStudio.exe)** · [版本与文件校验](https://github.com/FORSTNOVA/afterburner-studio/releases) · [GPU 功耗模式](GPU功耗模式.md)

## 升级到 v0.2.1

在托盘图标的右键菜单里选择「退出程序」，用 [v0.2.1 正式版](https://github.com/FORSTNOVA/afterburner-studio/releases/tag/v0.2.1) 替换原路径的 EXE，再启动程序。原有监控、叠层设置、显卡档位和自启选择都会保留。

如果 v0.2.0 打开「档位与启动」时提示 `Unexpected logon task definition`，升级后请直接打开该页核对自启状态。Windows 可以用账户名或安全标识符（SID）保存[登录触发器的账户](https://learn.microsoft.com/zh-cn/windows/win32/taskschd/logontrigger-userid)。v0.2.1 会按 SID 核对实际账户，同一账户的这两种写法都能识别，无需删除或重建已有任务。

## 第一次使用

1. 在已安装 NVIDIA 显卡驱动的 Windows 电脑上运行 `AfterburnerStudio.exe`。程序会请求管理员权限，用于启动 ETW 帧采集和访问硬件。
2. 打开「游戏与监控」。启动时自动扫描本机 Steam 游戏库，也可点击「刷新 Steam 库」。其他游戏用「添加 EXE」选取实际运行游戏画面的程序。
3. 在「监控与叠层」搜索指标。勾选「监控」可采集读数，勾选「游戏显示」会同时开启该项监控。「布局与样式」可调整顺序、位置、字体、颜色和字号。
4. 启动游戏。列表中的所有进程都在监控范围内，下拉框用于选择限帧配置。修改限帧后请重启对应游戏，填入 `0` 可关闭限帧。

透明叠层适用于窗口化和无边框模式。主窗口最小化后会收进系统托盘，监控继续运行。点击托盘图标可恢复窗口。

## 监控和记录

| 功能 | 使用说明 |
| --- | --- |
| Steam 自动识别 | 支持多个 Steam 库、单文件 v41 和分片 v42 缓存。对 3DMark 识别已安装的 DLC 测试进程。 |
| 帧率和帧时间 | 通过 PresentMon 采集游戏提交的帧。1% Low 使用最近 30 秒最慢 1% 帧的平均帧时间换算，首个完整窗口后每秒更新。 |
| 硬件指标 | 包括 CPU 占用、系统内存、游戏私有工作集、GPU 占用、温度、功耗、电压、核心及显存频率和显存用量。 |
| 扩展数据源 | 在「采集设置」启用 AIDA64 或 HWiNFO，并在对应软件中开启共享内存。内置监控可单独使用。 |
| 性能日志 | 在「监控与叠层」打开「性能日志」，按游戏会话保存 CSV。通过「查看曲线」打开记录。 |

内置逐核心与封装监控针对 Intel Core i5-14600K。读取硬件温度和封装功耗需要另行安装 [PawnIO](https://pawnio.eu/)。界面和叠层每 200 毫秒刷新，硬件读数每秒采样一次。

设置保存在当前 Windows 用户的 `HKCU\Software\AfterburnerStudio` 下。性能日志位于 `%LOCALAPPDATA%\AfterburnerStudio\Logs`。

## 显卡调校

「显卡调校」提供核心和显存偏移、功耗上限、风扇控制、VF 曲线编辑及 OC Scanner。可用操作取决于显卡和驱动。自动扫描会给显卡加负载，并可能替换已有的超频设置。只使用监控功能时无需启动扫描。

## 档位与启动

1. 在「显卡调校」中应用参数并确认稳定。打开「档位与启动」，选择 1 至 5 号档之一，输入名称，点「保存当前」。
2. 数字按钮只切换预览。点「应用档位」并确认，程序才会写入显卡并核对驱动读回。未应用的输入框数值不会存入档位。请先处理 VF 编辑器的草稿，并等自动扫描结束。
3. 如需开机自启，在正式 EXE 的「档位与启动」页打开开关，选择「仅监控」或一个已保存的档位，点「保存启动设置」。开机自启默认关闭。关闭时也要保存。

档位保存在当前用户的 `HKCU\Software\AfterburnerStudio\GpuProfiles`，包含 P0 核心与显存偏移、功耗上限、逐点 VF 偏移和各风扇的自动策略或固定目标。档位绑定显卡，切换档位不更改游戏限帧、监控项或叠层设置。

「重命名」只更改名称。「保存当前」会重新读取驱动，覆盖已有档位前会要求确认。覆盖启动档位后，下次登录会应用新参数。删除启动档位前，先更换启动档位或关闭自启并保存。

程序通过 Windows PowerShell 管理当前账户的 [Windows 登录任务](https://learn.microsoft.com/windows/win32/taskschd/logontrigger)。启用后，登录约 10 秒后启动监控并收进托盘。移动 EXE 后请重新保存启动设置。手动打开程序不会自动套用档位。已在托盘时，再次打开 EXE 可恢复主窗口。

**只将验证稳定的档位设为启动档位。** 如需临时跳过自动调校，登录后按住 Shift，直到托盘图标出现。显卡不匹配、缺少节点或参数越界时会停止应用并提示原因。

## 从源码构建

使用 64 位 Python 3.13（含 Tk）、PyInstaller 和 Visual Studio 的 MSVC x64 C++ 工具链及 Windows SDK。以下命令在项目根目录的 PowerShell 中执行。

```powershell
python -m pip install pyinstaller==6.22.3
.\build_standalone.ps1
```

构建结果为 `dist\AfterburnerStudio.exe`。打包脚本会自动编译功耗辅助程序。若直接运行源码，先执行 `.\build_power.ps1`，再运行 `.\start_admin.bat`。

### 测试

```powershell
python -X utf8 -m unittest discover -s tests -p "test_steam_games.py"
python -X utf8 -m unittest discover -s tests
```

第一条命令使用临时构造的 Steam 缓存。完整测试还包含原有网页面板的集成测试，需在默认目录安装 MSI Afterburner 和 RTSS，并提供相应的本地配置及 VF 档位。测试会将配置复制到临时目录。网页面板可通过 `python server.py --open` 单独运行。

单独运行档位和自启测试可使用 `python -X utf8 -m unittest discover -s tests -p "test_*profiles.py"`。这些测试模拟显卡写入和任务注册，不会更改本机调校或开机自启设置。

## 随附组件

- PresentMon 用于帧采集。[许可](vendor/PresentMon/LICENSE.txt) · [第三方声明](vendor/PresentMon/THIRD_PARTY.txt)
- PawnIO IntelMSR 模块用于 CPU 硬件读数。[来源、版本与校验值](vendor/PawnIO/NOTICE.txt) · [许可](vendor/PawnIO/COPYING)
- Source Code Pro Bold 用于叠层显示。[字体许可](vendor/SourceCodePro/LICENSE.md)
