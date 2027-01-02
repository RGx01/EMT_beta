"""
Insights' Carbon tab: import intensity, intensity after export, and a device's grid carbon (2 Jan 2027).

"Your intensity" was sum|net carbon| / sum|net kWh|: export added as if it were use, so a sunny midday's
export made the consumption look cleaner. Decided with the user: two figures, the import's own g/kWh and
the net carbon over the kWh bought (below zero where the export offset more); the line on timing reads the
import alone. And a device's card showed its own read x intensity, solar and battery included, beside Usage
Stats' grid share: it is the grid share here too, with its grams over all it used.

Made-up figures. Discriminating: every test fails on the parent, but the one labelled GUARD.
"""
import os
import re
import sys
import unittest

_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, _ROOT)
from tests.test_device_sensors_storage import _store    # noqa: E402

_SRC = open(os.path.join(_ROOT, "web", "templates", "insights.html"), encoding="utf-8").read()
CFG = {"meters": {
    "electricity_main": {"meta": {}, "channels": {"import": {}}},
    "heat_pump": {"meta": {"sub_meter": True, "parent_meter": "electricity_main", "meter_type": "heat_pump"},
                  "channels": {"import": {}}}}}


class TheFigures(unittest.TestCase):

    def setUp(self):
        from tests.test_server import server
        self.server = server
        self.st = _store()

    def _add(self, hour, meter, imp, exp, g_per_kwh, grid=None):
        bs = "2026-06-01T%02d:00:00" % hour
        with self.st._conn:
            self.st._conn.execute(
                "INSERT INTO blocks (block_start, block_end, meter_id, config_period_id, imp_kwh, "
                "imp_kwh_grid, exp_kwh, carbon_g) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                (bs, bs, meter, self.st.get_current_config_period_id(), imp, grid, exp,
                 (imp - exp) * g_per_kwh))

    def _insights(self):
        return self.server._aggregate_insights(self.st, CFG, "2026-06-01T00:00:00", "2026-06-02T00:00:00")

    def test_import_and_after_export(self):
        """1 kWh bought at 200 g, 3 sold at 100: it read (200 + 300) / 4 = 125."""
        self._add(18, "electricity_main", 1.0, 0.0, 200)
        self._add(12, "electricity_main", 0.0, 3.0, 100)
        d = self._insights()
        self.assertEqual((d["import_intensity"], d["net_intensity"]), (200.0, -100.0))

    def test_the_two_agree_with_no_export(self):
        self._add(18, "electricity_main", 1.0, 0.0, 200)
        self._add(19, "electricity_main", 3.0, 0.0, 100)
        d = self._insights()
        self.assertEqual((d["import_intensity"], d["net_intensity"]), (125.0, 125.0))

    def test_after_export_follows_the_custom_offset(self):
        self.st.save_settings({"co2_export_method": "custom", "co2_export_custom_intensity": 400.0})
        self._add(18, "electricity_main", 1.0, 0.0, 200)
        self._add(12, "electricity_main", 0.0, 1.0, 100)
        d = self._insights()
        self.assertEqual((d["import_intensity"], d["net_intensity"]), (200.0, -200.0))

    def test_only_export_has_neither(self):
        self._add(12, "electricity_main", 0.0, 3.0, 100)
        d = self._insights()
        self.assertEqual((d["import_intensity"], d["net_intensity"]), (None, None))

    def test_a_device_partly_on_solar(self):
        """It used 1 kWh, 0.3 from the grid at 150 g, and 1 kWh all from the grid at 100."""
        self._add(12, "electricity_main", 0.3, 0.0, 150)
        self._add(12, "heat_pump", 1.0, 0.0, 150, grid=0.3)
        self._add(20, "electricity_main", 1.5, 0.0, 100)
        self._add(20, "heat_pump", 1.0, 0.0, 100, grid=1.0)
        hp = self._insights()["sub_meters"]["heat_pump"]
        self.assertAlmostEqual(hp["carbon_g"], 45.0 + 100.0)
        self.assertAlmostEqual(hp["ci_imp_kwh"], 2.0)
        self.assertAlmostEqual(hp["ci_grid_kwh"], 1.3)
        self.assertEqual(hp["used_intensity"], 72.5)               # 145 / 2
        self.assertEqual(hp["avg_charge_intensity"], 111.5)        # 145 / 1.3

    def test_a_device_wholly_on_solar(self):
        self._add(12, "electricity_main", 0.0, 1.0, 150)
        self._add(12, "heat_pump", 1.0, 0.0, 150, grid=0.0)
        hp = self._insights()["sub_meters"]["heat_pump"]
        self.assertEqual((hp["carbon_g"], hp["used_intensity"], hp["avg_charge_intensity"]), (0.0, 0.0, None))

    def test_GUARD_a_device_wholly_on_the_grid_has_the_same_carbon(self):
        self._add(20, "electricity_main", 1.5, 0.0, 100)
        self._add(20, "heat_pump", 1.0, 0.0, 100)                  # no grid share stored: its own read
        hp = self._insights()["sub_meters"]["heat_pump"]
        self.assertEqual((hp["carbon_g"], hp["avg_charge_intensity"]), (100.0, 100.0))


class ThePage(unittest.TestCase):

    def test_both_figures_and_the_timing_from_import(self):
        self.assertNotIn("effective_intensity", _SRC)
        self.assertNotIn("Your intensity", _SRC)
        r = re.search(r"function renderInsights\(d\) \{(.*?)\n\}", _SRC, re.S).group(1)
        self.assertIn("var diff = d.import_intensity - d.grid_avg_intensity;", r)
        for id_, v in (("sum-imp-int", "fmtInt(d.import_intensity)"), ("sum-net-int", "fmtSignedInt(d.net_intensity)"),
                       ("hp-used-int", "fmtInt(hp.used_intensity)"), ("ev-used-int", "fmtInt(ev.used_intensity)")):
            self.assertIn('id="%s"' % id_, _SRC)
            self.assertIn(v, r)

    def test_a_devices_card_has_no_avoided_carbon_from_another_period(self):
        """The EV card is copied from a hidden one the last Intelligent period had written on."""
        hide = _SRC.index("document.getElementById('ev-saving-wrap').style.display = 'none';")
        self.assertLess(hide, _SRC.index("carbonCardsFor('card-ev', evCarbonDevs"))


if __name__ == "__main__":
    unittest.main()
