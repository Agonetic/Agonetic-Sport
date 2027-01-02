"""Exercise the local API handler with the same requests as the site."""

import json
from pathlib import Path
import shutil
import subprocess


def read_http(case, node, dsn, requests):
    done = subprocess.run([node, str(Path(__file__).resolve().with_name("read_http.mjs")), dsn, json.dumps(requests)],
                          capture_output=True, text=True, timeout=120)
    if case is not None:
        case.assertEqual(done.returncode, 0, done.stderr)
    elif done.returncode:
        raise AssertionError(done.stderr)
    return json.loads(done.stdout.strip().splitlines()[-1])


def read_paths(dsn, paths):
    """Run simple GETs, including during class setup before a test instance exists."""
    return read_http(None, shutil.which("node"), dsn, [{"path": path} for path in paths])
