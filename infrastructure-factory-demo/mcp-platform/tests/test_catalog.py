import unittest

from platform_mcp.catalog import (
    Catalog, RequestError, claim_id, git_path, parse_claim_id, parse_denial, suggest_params, team_binding_denial, product_kind, render_claim,
)

CATALOG = Catalog({
    "postgres": {
        "description": "db", "slo": "99.5%", "regions": ["eu", "us"], "dataClasses": ["internal"],
        "defaults": {"size": "S"},
        "sizes": {"S": {"cpu": "100m", "memory": "256Mi", "storage": "1Gi", "costPerDayEur": 1.9},
                  "XS": {"cpu": "50m", "memory": "192Mi", "storage": "1Gi", "costPerDayEur": 0.8}},
    },
    "preview": {"description": "pv", "slo": "best effort", "regions": ["eu"], "dataClasses": ["internal"],
                "costPerDayEur": 0.6, "defaults": {"ttlHours": 24}},
})


class RenderTest(unittest.TestCase):
    def test_database(self):
        c = render_claim("PostgresDatabase", {"size": "m", "region": "eu", "dataClass": "internal"},
                         "checkout", "Orders for the preview.", "developer-agent", "2026-11-29T10:00:00Z")
        self.assertEqual(c["metadata"]["name"], "checkout-db")
        self.assertEqual(c["metadata"]["namespace"], "team-checkout")
        self.assertEqual(c["spec"]["size"], "M")
        self.assertEqual(claim_id(c), "PostgresDatabase/team-checkout/checkout-db")
        self.assertEqual(git_path(c), "teams/checkout/postgresdatabase-checkout-db.yaml")

    def test_preview_defaults(self):
        c = render_claim("PreviewEnvironment", {"service": "checkout", "branch": "feature/Loyalty Points",
                                                "region": "eu", "database": "checkout-db"},
                         "checkout", "Review the loyalty feature.", "developer-agent", "t")
        self.assertEqual(c["metadata"]["name"], "checkout-feature-loyalty-points")
        self.assertEqual(c["spec"]["database"], {"name": "checkout-db"})
        self.assertNotIn("namespace", c["metadata"])
        self.assertEqual(CATALOG.claim_cost(c), 0.6)

    def test_missing_params_say_what_to_add(self):
        with self.assertRaisesRegex(RequestError, "dataClass"):
            render_claim("PostgresDatabase", {"region": "eu"}, "checkout", "Orders for the preview.", "a", "t")

    def test_enum_values_lower_case(self):
        c = render_claim("PostgresDatabase", {"size": "m", "region": "EU", "dataClass": "Internal"},
                         "checkout", "A sentence long enough.", "developer-agent", "2026-01-01T00:00:00Z")
        self.assertEqual((c["spec"]["size"], c["spec"]["region"], c["spec"]["dataClass"]), ("M", "eu", "internal"))

    def test_nested_products_say_one_per_call(self):
        with self.assertRaisesRegex(RequestError, "one product per catalog.request call"):
            render_claim("PostgresDatabase", {"PostgresDatabase": {"size": "M"}, "PreviewEnvironment": {}},
                         "checkout", "A sentence long enough.", "developer-agent", "2026-01-01T00:00:00Z")

    def test_aliases_and_ids(self):
        self.assertEqual(product_kind("postgres"), "PostgresDatabase")
        self.assertEqual(product_kind("PreviewEnvironment"), "PreviewEnvironment")
        self.assertEqual(parse_claim_id("PreviewEnvironment/checkout-x"), ("PreviewEnvironment", None, "checkout-x"))
        with self.assertRaises(RequestError):
            product_kind("kafka")

    def test_default_size_cost(self):
        c = {"kind": "PostgresDatabase", "spec": {}}
        self.assertEqual(CATALOG.claim_cost(c), 1.9)


class DenialTest(unittest.TestCase):
    def test_kyverno_message_verbatim(self):
        body = {"message": 'admission webhook "vpol.validate.kyverno.svc-fail-finegrained-budget-ceiling" denied the '
                           "request: Policy budget-ceiling failed: Denied by policy budget-ceiling: size M costs 6.40 "
                           "EUR/day, team checkout has 5.00 EUR/day left. Allowed sizes: XS, S."}
        self.assertEqual(parse_denial(400, body), [{
            "policy": "budget-ceiling",
            "message": "Denied by policy budget-ceiling: size M costs 6.40 EUR/day, team checkout has 5.00 "
                       "EUR/day left. Allowed sizes: XS, S.",
        }])

    def test_two_policies(self):
        body = {"message": "x denied the request: Policy a failed: first.; Policy b failed: second."}
        self.assertEqual([d["policy"] for d in parse_denial(400, body)], ["a", "b"])

    def test_schema_error(self):
        body = {"message": "invalid", "details": {"causes": [{"field": "spec.size", "message": "Unsupported value"}]}}
        self.assertEqual(parse_denial(422, body), [{"policy": "contract", "message": "spec.size: Unsupported value"}])


class SuggestTest(unittest.TestCase):
    BUDGET = ("Denied by policy budget-ceiling: size M costs 6.40 EUR/day, team checkout has 5.00 EUR/day left. "
              "Allowed sizes: XS, S.")
    REGION = ("Denied by policy region-eu-only: team checkout is EU-only and requested region us. "
              "Allowed regions: eu. Set region: eu.")

    def test_largest_size_that_fits(self):
        params = {"name": "checkout-db", "size": "M", "region": "eu"}
        out = suggest_params(params, [{"policy": "budget-ceiling", "message": self.BUDGET}])
        self.assertEqual(out, {"name": "checkout-db", "size": "S", "region": "eu"})
        self.assertEqual(params["size"], "M")  # the input stays as it was

    def test_size_and_region_together(self):
        out = suggest_params({"size": "M", "region": "us"}, [{"policy": "budget-ceiling", "message": self.BUDGET},
                                                            {"policy": "region-eu-only", "message": self.REGION}])
        self.assertEqual(out, {"size": "S", "region": "eu"})

    def test_no_suggestion_when_nothing_fits(self):
        msg = ("Denied by policy budget-ceiling: size XS costs 0.80 EUR/day, team checkout has 0.10 EUR/day left. "
               "Allowed sizes: none. Remove an existing request or ask the platform team for more budget.")
        self.assertIsNone(suggest_params({"size": "XS"}, [{"policy": "budget-ceiling", "message": msg}]))


class TeamBindingTest(unittest.TestCase):
    def test_own_team_and_platform_wide_pass(self):
        self.assertIsNone(team_binding_denial("developer-agent", "checkout", "checkout"))
        self.assertIsNone(team_binding_denial("platform-agent", "*", "payments"))

    def test_other_team_is_denied_with_what_to_do(self):
        d = team_binding_denial("developer-agent", "checkout", "payments")
        self.assertEqual(d["policy"], "team-binding")
        self.assertIn("acts for team checkout and may not request for team payments", d["message"])

    def test_missing_binding_fails_closed(self):
        self.assertIn("no team binding", team_binding_denial("x", None, "checkout")["message"])


if __name__ == "__main__":
    unittest.main()
