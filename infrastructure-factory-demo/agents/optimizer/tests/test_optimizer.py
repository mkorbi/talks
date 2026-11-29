import unittest

from agent_kit.goose import RunResult
from optimizer.run import record


class RecordTest(unittest.TestCase):
    def test_carries_pr_and_projected_effect(self):
        r = RunResult(outcome="proposed", pr_url="u", turns=4,
                      proposal={"projectedEffect": {"change": "-72%"}},
                      calls=[{"tool": "factory.metrics"}, {"tool": "change.propose", "verdict": "proposed"}])
        out = record(r)
        self.assertEqual(out["projectedEffect"], {"change": "-72%"})
        self.assertEqual(out["calls"][1], {"tool": "change.propose", "verdict": "proposed"})

    def test_recipe_loads_the_skill(self):
        from pathlib import Path
        recipe = (Path(__file__).parent.parent / "recipe.yaml").read_text()
        self.assertIn("improve-the-line", recipe)


if __name__ == "__main__":
    unittest.main()
