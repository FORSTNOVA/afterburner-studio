import csv
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock

from external_sensors import Reading
from performance_log import PerformanceLog, CPU_CLOCK, LOW, GPU_VOLTAGE, PREVIOUS_HEADERS, hardware_readings
from game_sessions import Process, game_groups
from performance_view import read_series


class PerformanceLogTests(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.log = PerformanceLog(Path(temp.name)/"Logs")
        self.addCleanup(self.log.close)
        self.cpu = Mock()
        self.cpu.options.enabled = True
        self.cpu.options.monitored = {"package.temp", "package.power"}
        self.cpu.peak_clock_mhz.return_value = 5300
        self.cpu.readings = {"package.temp": Reading("CPU","温度","54 °C"),
                             "package.power": Reading("CPU","功耗","62.8 W")}
        self.values = dict(cpu="23.4%",gpu="67%",temp="53 °C",power="100 W",clock="2870 MHz",
                           voltage="855 mV",memclock="15001 MHz",game="1280.0 MiB",ram="17.1 / 31.7 GiB",vram="3.25 / 15.92 GiB")
        self.game = Process(17,134414861523284100,"A.exe",1)

    def append(self, now, owner, frame, source=None):
        self.log.append(now, owner, source if source is not None else owner, frame, self.values["game"],
                        hardware_readings(self.values,self.cpu))

    def test_switching_power_source_keeps_watts_numeric_and_marks_estimates(self):
        self.values["power"] = "~96 W"
        self.append(45,self.game,None)
        self.values["power"] = "97 W"
        self.append(46,self.game,None)
        _,_,series,notes = read_series(self.log.last_file)
        self.assertEqual(series["GPU 功耗 (W)"], [96,97])
        self.assertIn("NVAPI 估算",notes[0])
        self.assertNotIn("估算",notes[1])

    def test_session_boundaries_flush_and_warmup(self):
        self.assertFalse(self.log.directory.exists())
        self.append(45,self.game,None)
        first = self.log.last_file
        self.append(46.1,self.game,(17,158,6.33,130,"A.exe"))
        self.append(50,self.game,None)
        self.append(52,self.game,(17,160,6.25,None,"A.exe"))
        self.log.finish_missing(53,{})
        target,times,series,notes = read_series(first)
        self.assertEqual(target,("A.exe","17"))
        self.assertEqual(times,[0,1.1,5,7,8])
        self.assertEqual(series[LOW],[None,130.0,None,None,None])
        self.assertEqual(series[GPU_VOLTAGE], [855,855,855,855,None])
        self.assertIn("启动于",notes[0])
        self.assertIn("无新帧",notes[2])
        self.assertIn("退出",notes[-1])
        self.append(54,self.game._replace(created=self.game.created+100),None)
        self.assertNotEqual(self.log.last_file,first)
        self.assertEqual(read_series(self.log.last_file)[1],[0])
        self.assertEqual(len(list(self.log.directory.rglob("*.csv"))),2)

    def test_parallel_games_and_3dmark_workload_restart(self):
        host = Process(31,self.game.created,"3DMark.exe",1)
        worker = Process(32,host.created+1,"3DMarkTimeSpy.exe",31)
        second = worker._replace(pid=33,parent=9,created=worker.created+1)
        names = ("3DMarkTimeSpy.exe","A.exe")
        for i, workload in enumerate([worker, None, second]):
            active = [host,self.game] if workload is None else [host,self.game,workload]
            groups = game_groups({p.pid:p for p in active},names)
            self.assertEqual(set(groups),{self.game,host})
            self.log.finish_missing(i,groups)
            self.append(i,self.game,None)
            self.append(i,host,None,workload)
        self.log.finish_missing(4,{})
        files = list(self.log.directory.rglob("*.csv"))
        self.assertEqual(len(files),2)
        path, = (p for p in files if p.parent.name == host.name)
        with path.open(encoding="utf-8-sig",newline="") as stream:
            rows = list(csv.DictReader(stream))
        self.assertEqual([r["采样 PID"] for r in rows],["32","31","33",""])

    def test_unavailable_channels_leave_reason_and_numeric_columns(self):
        self.cpu.peak_clock_mhz.side_effect = OSError("传感器离线")
        self.values["vram"] = "读取失败：NVML"
        self.values["voltage"] = "读取失败：驱动不支持"
        self.append(60,self.game,(17,60,16.67,None,"A.exe"))
        with self.log.last_file.open(encoding="utf-8-sig",newline="") as stream:
            row, = csv.DictReader(stream)
        self.assertEqual(row[CPU_CLOCK],"")
        self.assertEqual(row[GPU_VOLTAGE],"")
        self.assertIn("驱动不支持",row["采样状态"])
        self.assertIn("传感器离线",row["采样状态"])
        self.assertIn("NVML",row["采样状态"])
        self.assertEqual(row["整卡已用显存 (GiB)"],"")
        self.assertEqual(float(row["CPU 封装温度 (°C)"]),54)

    def test_previous_log_opens_without_voltage_series(self):
        path = self.log.directory.parent / "previous.csv"
        with path.open("w", encoding="utf-8-sig", newline="") as stream:
            writer = csv.DictWriter(stream, fieldnames=[k for k in PREVIOUS_HEADERS if k != GPU_VOLTAGE])
            writer.writeheader()
            writer.writerow({"游戏进程": "A.exe", "PID": "42", "经过秒数": "0"})
        self.assertNotIn(GPU_VOLTAGE, read_series(path)[2])
