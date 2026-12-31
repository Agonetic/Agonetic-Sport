"""Seal private captures or verify a pinned batch. Never contacts a site or reads credentials."""

import argparse
from pathlib import Path
import subprocess
import sys

if not __package__:  # trusted checkout from a different process run with -I -S
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
    __package__ = "backend.exports"

from .protocol import encode, read, require, sha, write_once
from .snapshot import check, inventory


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    subs = parser.add_subparsers(dest="action", required=True)
    subs.add_parser("inventory")
    seal = subs.add_parser("seal")
    seal.add_argument("capture")
    seal.add_argument("output")
    verify = subs.add_parser("verify")
    verify.add_argument("capture")
    verify.add_argument("--sha256", required=True)
    args = parser.parse_args()
    if args.action == "inventory":
        return list(inventory())
    sealed = args.action == "verify"
    value = check(read(args.capture, getattr(args, "sha256", None)), sealed)
    raw = encode(value)
    if sealed:
        require(sha(raw) == args.sha256, "non-canonical snapshot")
    else:
        write_once(args.output, raw)
    return dict(
        sha256=sha(raw),
        version=value["version"],
        version_sha256=value["version_sha256"],
        inputs_sha256=value["inputs_sha256"],
        engine=value["engine"],
        kind=value["kind"],
        rows=len(value["rows"]),
    )


if __name__ == "__main__":
    try:
        print(encode(main()).decode())
    except (OSError, ValueError, KeyError, TypeError, OverflowError, subprocess.SubprocessError) as exc:
        sys.exit(print(f"export: {exc}", file=sys.stderr) or 2)
