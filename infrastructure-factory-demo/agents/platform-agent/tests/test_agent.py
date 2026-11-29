import unittest

from agent_kit.goose import tool_name
from platform_agent.agent import alert_prompt
from platform_agent.app import Handler


def alert(fp: str, status: str = "firing") -> dict:
    return {"fingerprint": fp, "status": status, "startsAt": "2026-11-29T12:00:00Z",
            "labels": {"alertname": "PreviewNotReady", "service": "checkout",
                       "environment": "checkout-express-checkout", "namespace": "preview-checkout-express-checkout"},
            "annotations": {"summary": "checkout is not ready"}}


class HandlerTest(unittest.TestCase):
    def test_each_alert_once_until_resolved(self):
        h = Handler(agent=None)
        self.assertEqual(len(h.accept({"alerts": [alert("a")]})), 1)
        self.assertEqual(h.accept({"alerts": [alert("a")]}), [])  # Alertmanager repeat
        self.assertEqual(h.accept({"alerts": [alert("a", "resolved")]}), [])
        self.assertEqual(len(h.accept({"alerts": [alert("a")]})), 1)  # fires again later


class AgentTest(unittest.TestCase):
    def test_goose_tool_names_map_back(self):
        self.assertEqual(tool_name("platform__change_propose_3aea6928"), "change.propose")

    def test_prompt_names_the_environment(self):
        text = alert_prompt(alert("a"))
        self.assertIn("PreviewNotReady", text)
        self.assertIn("checkout-express-checkout", text)
        self.assertNotIn("\n", text)  # goose renders it into its YAML recipe



if __name__ == "__main__":
    unittest.main()
