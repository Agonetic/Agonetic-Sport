"""The read API's response headers (infra/aws/api.yaml, ViewerHeaders).

Failure modes, and what is expected:
- HTTPS not remembered -> Strict-Transport-Security, two years, includeSubDomains (the
  distribution's host has none of its own), never preload (a cloudfront.net name cannot be);
- a JSON or an image answer opened as a page, or framed by another site -> a policy that
  allows nothing (default-src 'none', frame-ancestors 'none') and X-Frame-Options DENY;
- the address of the page that read the API sent on -> Referrer-Policy no-referrer;
- the security headers overriding the CORS the site depends on -> CorsConfig unchanged:
  any origin, GET/HEAD/OPTIONS, no credentials, the same exposed headers;
- a route left without the policy -> test_api_cache_behaviors checks the header policies and
  status page settings on the same ordered map of routes as cache selection.
"""
import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
TEMPLATE = (ROOT / "infra/aws/api.yaml").read_text()


def block(name):
    found = re.findall(rf"\n  {name}:\n((?:    .*\n|\n)+?)(?=  \S)", TEMPLATE)
    assert len(found) == 1, f"{name}: expected once, found {len(found)}"
    return found[0]


class ApiSecurityHeadersTest(unittest.TestCase):
    def test_answers_are_not_pages(self):
        for name in ("ViewerHeaders", "MediaHeaders"):
            with self.subTest(policy=name):
                policy = block(name)
                security = re.search(r"\n        SecurityHeadersConfig:\n((?:          .*\n)+)", policy)
                self.assertIsNotNone(security, "SecurityHeadersConfig missing")
                headers = security.group(1)
                self.assertIn(
                    "StrictTransportSecurity: {AccessControlMaxAgeSec: 63072000, IncludeSubdomains: true, Preload: false, Override: true}",
                    headers,
                )
                self.assertIn("ContentTypeOptions: {Override: true}", headers)
                self.assertIn("FrameOptions: {FrameOption: DENY, Override: true}", headers)
                self.assertIn("ReferrerPolicy: {ReferrerPolicy: no-referrer, Override: true}", headers)
                csp = re.search(r"ContentSecurityPolicy: \{ContentSecurityPolicy: \"([^\"]+)\", Override: true\}", headers)
                self.assertIsNotNone(csp, "ContentSecurityPolicy missing")
                directives = dict(
                    (part.split()[0], part.split()[1:]) for part in (p.strip() for p in csp.group(1).split(";")) if part
                )
                self.assertEqual(directives["default-src"], ["'none'"])
                self.assertEqual(directives["frame-ancestors"], ["'none'"])
                self.assertNotIn("*", csp.group(1))

    def test_cors_is_unchanged(self):
        viewer = block("ViewerHeaders")
        media = block("MediaHeaders")
        self.assertIn("Name: vega-v2-media", media)
        common = """        CorsConfig:
          AccessControlAllowCredentials: false
          AccessControlAllowHeaders: {Items: ['*']}
          AccessControlAllowMethods: {Items: [GET, HEAD, OPTIONS]}
          AccessControlAllowOrigins: {Items: ['*']}
"""
        exposed = """          AccessControlExposeHeaders:
            Items: [ETag, Content-Length, Cache-Control, Age, X-Cache, X-Data-Source, Server-Timing, Retry-After, X-Amzn-ErrorType]
"""
        override = "          OriginOverride: true\n"
        self.assertIn(common + exposed + override, viewer)
        self.assertIn(common + override, media)


if __name__ == "__main__":
    unittest.main()
