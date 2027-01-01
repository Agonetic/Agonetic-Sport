"""The edge cache of the read API and the live reads (infra/aws/api.yaml; FAILURE_MODES_OPTIMISATIONS.md GH137-l, GH145).

Failure modes, and what is expected:
- the route's hour cut to a minute by the default policy (MaxTTL 60) -> a behaviour of its own, its cache policy
  MaxTTL 3600, the route's own s-maxage (GH137-l);
- every other answer that says more than a minute (profiles 300, archives 3600, the asset redirection 86400) cut to a
  minute -> the default policy's MaxTTL is a year: the origin decides (GH145-a);
- /live/config's minute cut to 2 s by LiveCache (MaxTTL 2) -> a behaviour for exactly live/config, before live/*, with
  its own policy (MaxTTL 60, DefaultTTL 2); LiveCache unchanged (MaxTTL 2), so a live match state is never served from
  an expired copy longer than before while the live function fails (GH145-b);
- an answer without freshness kept anyway, an error kept -> MinTTL 0 and DefaultTTL 0 on the API's policies, every
  listed error code at ErrorCachingMinTTL 0 (GH145-a, GH145-c);
- one season served for another (a cache key without the query) or a key split by headers or cookies -> the default
  policy's cache key, line for line (no cookie, no header, every query string, gzip and brotli);
- other routes held an hour, the private or live ones included -> the pattern is the route's path exactly (no wildcard),
  no other behaviour uses the new policy (GH137-l); no behaviour added, removed or moved to another policy (GH145-c);
- the behaviour losing what the default gives (the origin, HTTPS, OPTIONS for CORS, compression, the validators sent to
  the origin, the response headers) -> the default behaviour's settings, but the cache policy;
- a freshness the code says above the ceiling of the behaviour that serves it (silently cut) -> checked on the real
  helpers and answers by backend/api/test/edge-ttl.test.mjs (GH145-d to f), not by a scan of the sources.
"""
import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
TEMPLATE = (ROOT / "infra/aws/api.yaml").read_text()
YEAR = 31536000
# The managed policies (AWS's ids): CachingOptimized on the image copies, CachingDisabled on the status page.
CACHING_OPTIMIZED, CACHING_DISABLED = "658327ea-f89d-4fab-a63d-7e88639e58f6", "4135ea2d-6df8-44a3-9df3-4b5a84be39ad"


def block(name):
    found = re.findall(rf"\n  {name}:\n((?:    .*\n|\n)+?)(?=  \S)", TEMPLATE)
    assert len(found) == 1, f"{name}: expected once, found {len(found)}"
    return found[0]


def settings(text):
    """A behaviour's settings, one per line, as key -> value."""
    pairs = (line.strip().removeprefix("- ").split(": ", 1) for line in text.splitlines()
             if ": " in line and not line.lstrip().startswith("#"))
    return {key: value for key, value in pairs}


def behaviours():
    distribution = block("Distribution")
    listed = re.search(r"\n        CacheBehaviors:\n((?:          .*\n)+)", distribution).group(1)
    items = [i for i in re.split(r"\n(?=          - )", "\n" + listed) if i.strip()]
    default = re.search(r"\n        DefaultCacheBehavior:\n((?:          .*\n)+)", distribution).group(1)
    return [settings(i) for i in items], settings(default)


class OriginDecidesTest(unittest.TestCase):
    def test_the_cache_key_and_freshness_of_each_policy(self):
        # The API varies by query. Live reads never do. No cookies or headers fragment either cache.
        for resource, name, queries, ttl in (
            ("Cache", "vega-v2-api", "all", (0, 0, YEAR)),
            ("LeagueHistoryCache", "vega-v2-api-league-history", "all", (0, 0, 3600)),
            ("LiveCache", "vega-v2-live", "none", (0, 2, 2)),
            ("LiveConfigCache", "vega-v2-live-config", "none", (0, 2, 60)),
        ):
            with self.subTest(policy=resource):
                policy, key = block(resource).split("ParametersInCacheKeyAndForwardedToOrigin:\n", 1)
                self.assertIn(f"        Name: {name}\n", policy)
                fields = settings(policy)
                self.assertEqual(tuple(int(fields[k]) for k in ("MinTTL", "DefaultTTL", "MaxTTL")), ttl)
                self.assertEqual(
                    key,
                    "          CookiesConfig: {CookieBehavior: none}\n"
                    "          HeadersConfig: {HeaderBehavior: none}\n"
                    f"          QueryStringsConfig: {{QueryStringBehavior: {queries}}}\n"
                    "          EnableAcceptEncodingBrotli: true\n"
                    "          EnableAcceptEncodingGzip: true\n",
                )

    def test_the_behaviours_and_their_policies_are_unchanged(self):
        listed, default = behaviours()
        self.assertEqual(
            [(b["PathPattern"], b["CachePolicyId"], b["TargetOriginId"]) for b in listed],
            [
                ("data/*", CACHING_OPTIMIZED, "media"),
                ("live/config", "!Ref LiveConfigCache", "live"),
                ("live/*", "!Ref LiveCache", "live"),
                ("api/ops/*", CACHING_DISABLED, "api"),
                ("api/league-history", "!Ref LeagueHistoryCache", "api"),
                ("api/read/home-favourites", "!Ref Cache", "api"),
            ],
        )
        self.assertEqual((default["CachePolicyId"], default["TargetOriginId"]), ("!Ref Cache", "api"))
        self.assertNotIn("OriginRequestPolicyId", default, "GH #152: public routes omit Validators so Miss populates edge cache")
        by_path = {b["PathPattern"]: b for b in listed}
        self.assertEqual(by_path["api/read/home-favourites"]["OriginRequestPolicyId"], "!Ref Validators")
        # Cached images have their own headers. The other routes and the default all use ViewerHeaders.
        self.assertEqual(default["ResponseHeadersPolicyId"], "!Ref ViewerHeaders")
        for pattern, behaviour in by_path.items():
            headers = "!Ref MediaHeaders" if pattern == "data/*" else "!Ref ViewerHeaders"
            self.assertEqual(behaviour["ResponseHeadersPolicyId"], headers, pattern)
        self.assertEqual(by_path["data/*"]["AllowedMethods"], "[GET, HEAD, OPTIONS]")
        self.assertEqual(by_path["api/ops/*"], {
            "PathPattern": "api/ops/*", "TargetOriginId": "api", "ViewerProtocolPolicy": "https-only",
            "AllowedMethods": "[GET, HEAD]", "CachedMethods": "[GET, HEAD]", "Compress": "false",
            "CachePolicyId": CACHING_DISABLED, "OriginRequestPolicyId": "!Ref OpsHeaders",
            "FunctionAssociations": "[{EventType: viewer-request, FunctionARN: !GetAtt EdgeFamily.FunctionMetadata.FunctionARN}]",
            "ResponseHeadersPolicyId": "!Ref ViewerHeaders",
        })
        # First match wins. Config must precede live/* and inherit everything except its minute-long policy.
        self.assertEqual(by_path["live/config"], {
            **by_path["live/*"], "PathPattern": "live/config", "CachePolicyId": "!Ref LiveConfigCache",
        })
        # League history is public. It inherits the API defaults except for the gate and its one-hour policy.
        self.assertIn("!If [PaywallOn, ", default["FunctionAssociations"])
        history = by_path["api/league-history"]
        self.assertIn("!GetAtt EdgeFamily.", history["FunctionAssociations"])
        self.assertEqual(history, {
            **default, "PathPattern": "api/league-history", "CachePolicyId": "!Ref LeagueHistoryCache",
            "FunctionAssociations": history["FunctionAssociations"],
        })

    def test_what_the_worker_asks_of_the_ops_reads_reaches_the_api(self):
        """The distribution hands on the parameters it names, no other: an address with one more would answer 400 for ever."""
        named = re.search(r"QueryStringBehavior: whitelist, QueryStrings: \[([^\]]*)\]", block("OpsHeaders"))[1].split(", ")
        asked = set()
        for module in ("home_snapshots", "match_pages", "player_pages", "kept_reads"):
            source = (Path(__file__).resolve().parents[1] / f"vega/{module}.py").read_text()
            addresses = re.findall(r'f"\{[a-z_.]+\}(/api/ops/[^"]*)"', source)
            self.assertTrue(addresses, module)
            asked |= {name for address in addresses for name in re.findall(r"[?&](\w+)=", address)}
        self.assertEqual(asked, set(named))

    def test_errors_are_never_kept(self):
        distribution = block("Distribution")
        codes = re.findall(r"\{ErrorCode: (\d+), ErrorCachingMinTTL: (\d+)\}", distribution)
        self.assertEqual({int(c) for c, _ in codes}, {400, 403, 404, 405, 500, 502, 503, 504})
        self.assertEqual({int(t) for _, t in codes}, {0})

    def test_worker_service_keeps_single_task_replace_to_protect_db_connections(self):
        worker = (ROOT / "infra/aws/worker.yaml").read_text()
        service = re.search(r"\n  Service:\n((?:    .*\n|\n)+?)(?=  \S)", worker).group(1)
        backfill = re.search(r"\n  BackfillService:\n((?:    .*\n|\n)+?)(?=  \S)", worker).group(1)
        # Overlap (100/200) would double collect/calc connections (8/6 vs 6/4 limit -> 53300) and Transfermarkt scrape rate.
        self.assertIn("MinimumHealthyPercent: 0", service)
        self.assertIn("MaximumPercent: 100", service)
        self.assertIn("DeploymentCircuitBreaker: {Enable: true, Rollback: true}", service)
        self.assertIn("MinimumHealthyPercent: 0", backfill)
        self.assertIn("MaximumPercent: 100", backfill)


if __name__ == "__main__":
    unittest.main()
