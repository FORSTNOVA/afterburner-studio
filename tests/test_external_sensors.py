import _winapi as win
from contextlib import ExitStack, contextmanager
import mmap
import struct
import time
import unittest
from unittest.mock import patch
import uuid

import external_sensors as sensors
from external_sensors import Reading


AIDA = (b"<temp><id>TCPUPKG</id><label>CPU Package</label><value>58</value></temp>"
        b"<pwr><id>PCPUPKG</id><label>CPU Package</label><value>114.5</value></pwr>\0")


def hwinfo_bytes(version=2):
    ss, rs = (392, 460) if version == 2 else (264, 316)
    ro = 48 + ss
    data = bytearray(ro + rs)
    struct.pack_into("<4sIIq7I", data, 0, b"HWiS", version, 1, int(time.time()),
                     48, ss, 1, ro, rs, 1, 2000)
    struct.pack_into("<II", data, 48, 123, 0)
    struct.pack_into("<III", data, ro, 1, 0, 5)
    struct.pack_into("<d", data, ro + 284, 48.5)
    def put(offset, text):
        val = text.encode("utf8" if version == 2 else "mbcs")
        data[offset:offset + len(val)] = val
    put(48 + (264 if version == 2 else 136), "CPU")
    put(ro + (316 if version == 2 else 140), "封装温度" if version == 2 else "Package")
    put(ro + (444 if version == 2 else 268), "°C" if version == 2 else "C")
    return data


@contextmanager
def publications():
    prefix = "AfterburnerQA-" + uuid.uuid4().hex
    with ExitStack() as stack:
        stack.enter_context(patch.multiple(sensors, AIDA_MAP=prefix+"A", HWI_MAP=prefix+"H", HWI_MUTEX=prefix+"M"))
        mutex = win.CreateMutexW(0, False, sensors.HWI_MUTEX)
        stack.callback(win.CloseHandle, mutex)
        aida = stack.enter_context(mmap.mmap(-1, 4096, tagname=sensors.AIDA_MAP))
        hwi = stack.enter_context(mmap.mmap(-1, 32 * 2**20, tagname=sensors.HWI_MAP))
        aida.write(AIDA)
        hwi.write(hwinfo_bytes())
        yield aida, hwi


class ExternalSensorTests(unittest.TestCase):
    def test_live_windows_mapping(self):
        with publications():
            self.assertEqual(sensors.read_aida()["temp:TCPUPKG"].value, "58 °C")
            self.assertEqual(sensors.read_hwinfo()["7B:0:1:5"], Reading("CPU", "封装温度", "48.5 °C"))

    def test_v1_and_invalid_group(self):
        data = hwinfo_bytes(1)
        self.assertEqual(sensors.parse_hwinfo(data)["7B:0:1:5"].value, "48.5 C")
        struct.pack_into("<I", data, 48+264+4, 4)
        with self.assertRaisesRegex(ValueError, "未知设备"):
            sensors.parse_hwinfo(data)

    def test_dead_stale_short(self):
        data = hwinfo_bytes()
        with self.assertRaisesRegex(ValueError, "长度"):
            sensors.parse_hwinfo(data[:-1])
        struct.pack_into("<q",data,12,1)
        with self.assertRaisesRegex(ValueError, "停止更新"):
            sensors.parse_hwinfo(data)
        data[:4] = b"DAED"
        with self.assertRaisesRegex(ValueError, "停止共享"):
            sensors.parse_hwinfo(data)

    def test_missing_map_is_never_created(self):
        for _ in range(2):
            with self.assertRaises(FileNotFoundError):
                sensors.snapshot("StudioNoPublisher" + self.id())
        with patch.object(sensors, "HWI_MUTEX", "StudioNoPublisher" + self.id()):
            with self.assertRaises(FileNotFoundError):
                sensors.read_hwinfo()

    def test_aida_units_and_id(self):
        records = sensors.parse_aida(AIDA)
        self.assertEqual(records["pwr:PCPUPKG"].value, "114.5 W")
        with self.assertRaisesRegex(ValueError, "重复"):
            sensors.parse_aida(AIDA[:-1] + AIDA)

    def test_aida_reports_xml_error(self):
        with self.assertRaisesRegex(ValueError, "AIDA64 .*XML") as error:
            sensors.parse_aida(b"<temp></pwr>\0")
        self.assertEqual(type(error.exception.__cause__).__name__, "ParseError")
