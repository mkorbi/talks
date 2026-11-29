import unittest

from merge_bot.rules import decide, product_of

TEAM = {"presenter"}  # stands in for Gitea: their reviews are "official"


def review(user, state="APPROVED", **kw):
    return {"user": {"login": user}, "state": state, "official": user in TEAM, **kw}


class DecideTest(unittest.TestCase):
    def test_low_merges_without_human(self):
        d = decide({"risk/low", "kind/claim"}, True, [])
        self.assertEqual((d.action, d.approval), ("merge", "none"))

    def test_nothing_merges_without_dry_run(self):
        self.assertEqual(decide({"risk/low"}, False, []).action, "wait")

    def test_medium_needs_a_human(self):
        self.assertEqual(decide({"risk/medium"}, True, []).action, "wait")
        self.assertEqual(decide({"risk/medium"}, True, [review("factory-bot")]).action, "wait")
        d = decide({"risk/medium"}, True, [review("alex")])
        self.assertEqual((d.action, d.approval, d.approved_by), ("merge", "human", "alex"))

    def test_high_and_composition_need_platform_team(self):
        for labels in ({"risk/high"}, {"risk/low", "kind/composition"}, set()):
            self.assertEqual(decide(labels, True, [review("alex")]).action, "wait", labels)
            self.assertEqual(decide(labels, True, [review("presenter")]).approval, "platform-team")

    def test_stale_or_rejected(self):
        self.assertEqual(decide({"risk/medium"}, True, [review("alex", stale=True)]).action, "wait")
        self.assertEqual(decide({"risk/medium"}, True, [review("alex"), review("bo", "REQUEST_CHANGES")]).action, "wait")

    def test_product(self):
        self.assertEqual(product_of(["teams/checkout/postgresdatabase-checkout-db.yaml"]), "postgres")
        self.assertEqual(product_of(["platform/catalog/catalog-defaults.yaml"]), "catalog")


if __name__ == "__main__":
    unittest.main()
