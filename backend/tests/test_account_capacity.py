"""The account store's connections fit its login, by construction (backend/account/FAILURE_MODES.md M10).

Failure modes, and what is expected:
- more copies of the store than the login has connections -> the store's reserved concurrency
  (infra/aws/account.yaml) and its pool size (backend/account/lambda/store-index.mjs) are read
  from where they are set, and the login holds twice the copies' connections (a deploy leaves
  the old copies beside the new ones) plus a margin of 2 for a diagnostic session;
- a copy that sleeps and never gives its connection back -> the base closes its idle session
  within two minutes;
"""
import unittest
from pathlib import Path

from vega import migrate

if __package__:
    from .template_blocks import one
else:
    from template_blocks import one

ROOT = Path(__file__).resolve().parents[2]
TEMPLATE = (ROOT / "infra/aws/account.yaml").read_text()
STORE = (ROOT / "backend/account/lambda/store-index.mjs").read_text()


class AccountCapacityTest(unittest.TestCase):
    def test_the_login_holds_two_generations_of_copies(self):
        store = one(r"\n  Store:\n    Type: AWS::Lambda::Function\n((?:    [^\n]*\n)+)", TEMPLATE, "the store function")
        copies = int(one(r"\n      ReservedConcurrentExecutions: (\d+)\n", store, "the store's reserved concurrency"))
        per_copy = int(one(r"\bmax: (\d+),", STORE, "pool size of a copy"))
        self.assertEqual(migrate.CONNECTION_LIMITS["account"], 2 * copies * per_copy + migrate.ACCOUNT_MARGIN)

    def test_a_sleeping_copy_gives_its_connection_back(self):
        idle_ms = int(one(r"\bidleSessionMs: ([\d_]+)", STORE, "idle session limit").replace("_", ""))
        self.assertGreaterEqual(idle_ms, 30_000)
        self.assertLessEqual(idle_ms, 120_000)


if __name__ == "__main__":
    unittest.main()
