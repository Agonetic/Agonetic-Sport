"""One shared copy of the read API's answers beside its function (infra/aws/api.yaml, Distribution, Origin Shield).

Failure modes, and what is expected (docs/audits/2026-12-30/FAILURE_MODES_ORIGIN_SHIELD.md):
- OS1, the setting dropped by a later edit, or in a region that is not the function's: every read would cross the ocean twice -> the `api`
  origin has it, in the region the stacks are deployed to;
- OS2, the live scores through one more copy: shown later, and each read of them charged -> the `live` origin does not have it, nor the images.
"""
import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
TEMPLATE = (ROOT / "infra/aws/api.yaml").read_text()
DEPLOY = (ROOT / "infra/aws/deploy.sh").read_text()


def origins():
    found = re.search(r"\n        Origins:\n((?:          .*\n)+)", TEMPLATE)
    assert found, "Distribution.Origins missing"
    return {re.match(r"\S+", part).group(): part for part in found.group(1).split("          - Id: ")[1:]}


class ApiOriginShieldTest(unittest.TestCase):
    def test_the_read_api_alone_has_it_in_the_region_of_its_function(self):
        region = re.search(r"AWS_REGION=\$\{AWS_REGION:-([a-z0-9-]+)\}", DEPLOY).group(1)
        parts = origins()
        self.assertEqual(sorted(parts), ["api", "live", "media"])
        self.assertIn(f"\n            OriginShield: {{Enabled: true, OriginShieldRegion: {region}}}\n", parts["api"])
        for other in ("live", "media"):
            self.assertNotIn("OriginShield", parts[other], other)


if __name__ == "__main__":
    unittest.main()
