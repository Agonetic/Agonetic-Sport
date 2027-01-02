"""Read a single configuration value or resource from a deployment template."""

from functools import cache
from pathlib import Path
import re


@cache
def api_template():
    return (Path(__file__).resolve().parents[2] / "infra/aws/api.yaml").read_text()


def one(pattern, text, what, *, flags=re.S):
    found = re.findall(pattern, text, flags)
    if len(found) != 1:
        raise AssertionError(f"{what}: expected once, found {len(found)}")
    return found[0]


def block(name):
    return one(rf"\n  {name}:\n((?:    .*\n|\n)+?)(?=  \S)", api_template(), name, flags=0)


def worker_block(text, name):
    return one(rf"\n  {re.escape(name)}:\n((?:    [^\n]*\n|\n)+)", text, name, flags=0)
