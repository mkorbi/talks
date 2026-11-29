import unittest

import yaml

from platform_mcp.catalog import Catalog
from platform_mcp.optimize import Database, defaults_from_file, on_fraction, project, report

CATALOG = Catalog({"postgres": {"defaults": {"size": "S", "scaleToZeroAfterIdleMinutes": 0}, "sizes": {
    "XS": {"costPerDayEur": 0.80}, "S": {"costPerDayEur": 1.90}, "M": {"costPerDayEur": 6.40}}}})


def db(size: str, size_from: str, samples: list[float]) -> Database:
    return Database({"size": size, "size_from": size_from, "environment": f"env-{size}"}, samples)


class OnFractionTest(unittest.TestCase):
    def test_never_scaled_down(self):
        self.assertEqual(on_fraction([0, 0, 0], 0), 1.0)

    def test_runs_while_active_and_for_the_idle_period(self):
        samples = [0, 1, 0, 0, 0, 0, 0, 0, 0, 0]  # one active slot, then idle
        # 10 minutes = 2 slots after the last activity, plus the active slot itself
        self.assertAlmostEqual(on_fraction(samples, 10), 3 / 10)

    def test_idle_from_the_start(self):
        self.assertEqual(on_fraction([0] * 12, 30), 0.0)


class ProjectTest(unittest.TestCase):
    def test_named_sizes_are_kept(self):
        fleet = [db("S", "default", [0] * 10), db("M", "request", [0] * 10)]
        self.assertEqual(project(fleet, CATALOG, "S", 0)["fleetCostPerDayEur"], "8.30")
        self.assertEqual(project(fleet, CATALOG, "XS", 0)["fleetCostPerDayEur"], "7.20")  # only S -> XS

    def test_report_with_what_if(self):
        fleet = [db("S", "default", [0] * 9 + [0.5]), db("M", "request", [0.5] * 10)]
        out = report(fleet, CATALOG, "7d", {"defaultSize": "xs", "scaleToZeroAfterIdleMinutes": 30})
        self.assertEqual(out["current"]["costPerUnitEur"], "4.15")
        self.assertEqual(out["projected"]["defaultSize"], "XS")
        self.assertEqual(out["summary"]["idleMostOfTheTimeOnDefaultSize"], 0)  # 10% active is not < 10%
        self.assertEqual(out["currentDefaults"]["lines"]["size"], "size: S")
        self.assertTrue(out["costPerUnitChange"].startswith("-"))

    def test_alternatives_sorted_and_never_larger(self):
        fleet = [db("S", "default", [0] * 9 + [0.5]), db("M", "request", [0.5] * 10)]
        alts = report(fleet, CATALOG, "7d")["alternatives"]
        self.assertEqual({a["defaultSize"] for a in alts}, {"XS", "S"})  # M costs more than the default S
        self.assertEqual(len(alts), 8)
        costs = [float(a["costPerUnitEur"]) for a in alts]
        self.assertEqual(costs, sorted(costs))

    def test_unknown_size_is_refused(self):
        with self.assertRaises(ValueError):
            report([db("S", "default", [0])], CATALOG, "7d", {"defaultSize": "XXL"})


class DefaultsFileTest(unittest.TestCase):
    def test_reads_the_configmap(self):
        cm = {"data": {"catalog.yaml": yaml.safe_dump(
            {"postgres": {"defaults": {"size": "XS", "scaleToZeroAfterIdleMinutes": 30}, "sizes": {}}})}}
        self.assertEqual(defaults_from_file(yaml.safe_dump(cm)), ("XS", 30))
        self.assertIsNone(defaults_from_file("not: [valid"))


if __name__ == "__main__":
    unittest.main()
