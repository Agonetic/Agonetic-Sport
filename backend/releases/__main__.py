"""Private decisions and monitoring only. No public activation or execution of supplied artifacts."""

import argparse
import sqlite3
import subprocess
import sys

from .desk import apply
from ..exports.protocol import encode


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    subs = parser.add_subparsers(dest="action", required=True)
    for action, fields in {
        "stage": ["manifest", "artifact"],
        "pair": ["snapshot", "sha256", "predictions", "publisher", "signature"],
        "settle": ["results"],
        "approve": ["by"],
        "rollback": [],
        "status": [],
    }.items():
        sub = subs.add_parser(action)
        for option in ("store", "release", *fields):
            sub.add_argument("--" + option, required=True)
    return apply(**vars(parser.parse_args()))


if __name__ == "__main__":
    try:
        print(encode(main()).decode())
    except (ValueError, TypeError, KeyError, OSError, OverflowError, sqlite3.Error, subprocess.SubprocessError) as exc:
        print(f"release: {exc}", file=sys.stderr)
        sys.exit(2)
