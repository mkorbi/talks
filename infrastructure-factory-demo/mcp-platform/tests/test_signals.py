import unittest

from platform_mcp.server import parse_time, suspected_change

ENV = {"claimId": "PreviewEnvironment/checkout-x", "team": "checkout", "namespace": "preview-checkout-x"}
PATH = "teams/checkout/previewenvironment-checkout-x.yaml"


def sync(sha: str, at: str, files: list[str], title: str = "change (#7)") -> dict:
    return {"commit": sha, "commitUrl": "u", "title": title, "deployedAt": at, "files": files}


class SuspectedChangeTest(unittest.TestCase):
    def test_latest_change_to_the_environment_before_the_alert(self):
        syncs = [sync("revert", "2026-11-29T12:00:30Z", [PATH]),          # after the alert started
                 sync("faulty", "2026-11-29T11:59:40Z", [PATH]),          # the cause
                 sync("db", "2026-11-29T11:59:50Z", ["teams/checkout/postgresdatabase-db.yaml"]),
                 sync("older", "2026-11-29T11:50:00Z", [PATH])]
        alerts = [{"namespace": "preview-checkout-x", "since": "2026-11-29T12:00:05.123456789Z"}]
        got = suspected_change(ENV, syncs, alerts)
        self.assertEqual(got["commit"], "faulty")
        self.assertEqual(got["secondsBeforeAlert"], 25)
        self.assertTrue(got["prUrl"].endswith("/pulls/7"))

    def test_no_change_to_the_environment(self):
        self.assertIsNone(suspected_change(ENV, [sync("db", "2026-11-29T11:59:50Z", ["other.yaml"])], []))

    def test_nanosecond_timestamps(self):
        self.assertEqual(parse_time("2026-11-29T12:00:00.123456789Z").microsecond, 123456)


if __name__ == "__main__":
    unittest.main()
