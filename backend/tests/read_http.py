"""Exercise the local API handler with the same requests as the site."""

import json
from pathlib import Path
import subprocess


def read_http(case, node, dsn, requests):
    done = subprocess.run([node, str(Path(__file__).resolve().with_name("read_http.mjs")), dsn, json.dumps(requests)],
                          capture_output=True, text=True, timeout=120)
    case.assertEqual(done.returncode, 0, done.stderr)
    return json.loads(done.stdout.strip().splitlines()[-1])
