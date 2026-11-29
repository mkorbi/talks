import json
import unittest
from pathlib import Path

from agent_kit.goose import RunResult, config, parse_stream, tool_name

FIXTURE = Path(__file__).parent / "fixtures" / "goose-env-status.jsonl"


def proposal_events() -> list[str]:
    """A tool request and its result, as goose streams them."""
    return [json.dumps(e) for e in [
        {"type": "message", "message": {"role": "assistant", "content": [{"type": "toolRequest", "id": "t1",
         "toolCall": {"status": "success", "value": {"name": "platform__change_propose_1a2b3c4d",
                                                      "arguments": {"target": "instance"}}}}]}},
        {"type": "message", "message": {"role": "user", "content": [{"type": "toolResponse", "id": "t1",
         "toolResult": {"status": "success", "value": {"content": [{"type": "text", "text": json.dumps(
             {"verdict": "proposed", "prUrl": "http://gitea/pulls/4"})}]}}}]}},
        {"type": "message", "message": {"role": "assistant", "content": [{"type": "text", "text": "Proposed "}]}},
        {"type": "message", "message": {"role": "assistant", "content": [{"type": "text", "text": "PR 4."}]}},
        {"type": "complete", "total_tokens": 1234},
    ]]


class GooseTest(unittest.TestCase):
    def test_tool_names(self):
        self.assertEqual(tool_name("platform__catalog_request_dc770f5b"), "catalog.request")
        self.assertEqual(tool_name("load_skill"), "load_skill")

    def test_real_stream_with_banner(self):
        r = RunResult()
        parse_stream(["   __( O)>  banner", *FIXTURE.read_text().splitlines()], r)
        self.assertEqual([c["tool"] for c in r.calls], ["env.status"])
        self.assertEqual(r.outcome, "no_change")
        self.assertGreater(r.tokens, 0)
        self.assertTrue(r.final)

    def test_proposal_found(self):
        r = RunResult()
        parse_stream(proposal_events(), r)
        self.assertEqual((r.outcome, r.pr_url, r.final, r.tokens), ("proposed", "http://gitea/pulls/4", "Proposed PR 4.", 1234))

    def test_config_has_only_the_platform(self):
        c = config("http://gw:8080/", "k", "factory-agent")
        enabled = [n for n, e in c["extensions"].items() if e["enabled"]]
        self.assertEqual(enabled, ["platform"])
        self.assertEqual(c["extensions"]["platform"]["headers"], {"Authorization": "Bearer k"})
        self.assertFalse(c["GOOSE_TELEMETRY_ENABLED"])


if __name__ == "__main__":
    unittest.main()
