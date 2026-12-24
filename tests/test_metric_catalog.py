import unittest
from dataclasses import replace
from types import SimpleNamespace

from external_sensors import Reading
from metric_catalog import ALL, BUILTIN, CORE_LOAD, CORE_TEMP, catalogue, groups_for
from monitor_options import METRICS, MonitorOptions, SourceOptions, toggle_metric
from standalone import OSD_LABELS


class SelectionTests(unittest.TestCase):
    def setUp(self):
        self.base = MonitorOptions(frozenset({"gpu", "fps"}), frozenset({"fps"}), True)
        self.cpu = SimpleNamespace(
            supported=True, name="内置 CPU",
            labels={"package.power":"封装功耗", "core.0":"P 核 1 温度", "core.0.usage":"P 核 1 占用"},
            overlay_labels={"package.power":"CPU power", "core.0":"P1 temperature", "core.0.usage":"P1 usage"},
            load_keys={"core.0.usage":0},
            options=SourceOptions(True,frozenset({"package.power","core.0"}),frozenset({"package.power"})))
        self.sensors = SimpleNamespace(cpu=self.cpu, sources={
            "AIDA64": SimpleNamespace(readings={"T":Reading("temp","CPU Package","48 °C")},
                                      options=SourceOptions(True,frozenset({"T"}),frozenset())),
            "HWiNFO": SimpleNamespace(readings={"T":Reading("CPU","CPU Package","48 °C")},
                                      options=SourceOptions(True,frozenset({"T"}),frozenset({"T"})))})

    def items(self, source=ALL, scope="all", query=""):
        rows = catalogue(self.base, self.sensors, OSD_LABELS)
        return [row for group in groups_for(rows,source,scope,query).values() for row in group]

    def test_catalogue_has_each_native_metric_once(self):
        items = self.items(source=BUILTIN)
        self.assertCountEqual([r.key for r in items if not r.source], METRICS)
        self.assertEqual(len(items),len(METRICS)+3)
        self.assertEqual([i.group for i in items if i.key.startswith("core.")],[CORE_TEMP,CORE_LOAD])

    def test_search_group_unit_english_and_multiword(self):
        for query, ident in [("vRam","vram"),("显存 频率","memclock"), ("1%low","low"),
                             ("cpu 封装","内置 CPU/package.power"), ("P核1 占用","内置 CPU/core.0.usage"),
                             ("aida64 CPU","AIDA64/T"), ("温度 package","AIDA64/T")]:
            with self.subTest(query=query):
                self.assertEqual([r.ident for r in self.items(query=query)],[ident])
        self.assertFalse(self.items(source="HWiNFO",query="aida64"))

    def test_overlay_filter_counts_and_distinct_keys(self):
        self.assertEqual({r.ident for r in self.items(scope="overlay")},
                         {"fps","内置 CPU/package.power","HWiNFO/T"})
        self.assertEqual({r.ident for r in self.items(scope="monitor",query="Package")},
                         {"AIDA64/T","HWiNFO/T","内置 CPU/package.power"})
        self.assertFalse(self.items(source="AIDA64",scope="overlay"))
        self.base = replace(self.base,show_overlay=False)
        self.assertEqual(len(self.items(scope="overlay")),3)

    def test_search_uses_specific_frame_name_and_common_names(self):
        for query, key in [("帧时间", "ms"), ("帧率", "fps"), ("帧数", "fps"),
                           ("显卡 温度", "temp"), ("游戏内存", "game"), ("显存占用", "vram")]:
            with self.subTest(query=query):
                self.assertEqual([r.key for r in self.items(query=query)], [key])
        self.assertCountEqual([r.key for r in self.items(query="帧")], ["fps", "ms", "low"])
        self.assertCountEqual([r.key for r in self.items(query="RAM")], ["game", "ram"])
        self.assertEqual([r.key for r in self.items(query="显卡温度")], ["temp"])

    def test_disabled_sources_dont_appear_as_active(self):
        self.cpu.options = replace(self.cpu.options,enabled=False)
        self.assertEqual([i.ident for i in self.items(source=BUILTIN,scope="overlay")],["fps"])
        self.cpu.options = replace(self.cpu.options,enabled=True)
        self.cpu.supported = False
        self.assertEqual(len(self.items(source=BUILTIN)),len(METRICS))
        self.sensors.sources["HWiNFO"].readings.clear()
        self.assertEqual([r.ident for r in self.items(scope="overlay")],["fps"])

    def test_monitor_and_display_are_consistent_for_all_sources(self):
        for opts in (self.base,self.cpu.options,self.sensors.sources["AIDA64"].options):
            displayed = toggle_metric(opts,"temp","overlay")
            self.assertIn("temp",displayed.monitored)
            self.assertIn("temp",displayed.overlay)
            hidden = toggle_metric(displayed,"temp","overlay")
            self.assertIn("temp",hidden.monitored)
            self.assertEqual(hidden.overlay,opts.overlay)
            self.assertEqual(toggle_metric(displayed,"temp","monitor"),opts)
            self.assertEqual(toggle_metric(hidden,"temp","monitor"),opts)
            self.assertEqual(toggle_metric(opts,"temp","monitor"),hidden)

    def test_invalid_action_is_explicit(self):
        with self.assertRaisesRegex(ValueError,"未知"):
            toggle_metric(self.base,"temp","invalid")
