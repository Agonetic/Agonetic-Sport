"""Strict local evidence format shared by the exporter and the private release desk."""

import hashlib
import json
import math
import os
from pathlib import Path
import re
import tempfile


def encode(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()


def sha(data):
    return hashlib.sha256(data).hexdigest()


def unique(items):
    result = {}
    for key, value in items:
        if key in result:
            raise ValueError(f"duplicate field {key}")
        result[key] = value
    return result


def require(condition, label):
    if not condition:
        raise ValueError(label)


def read(path, expected=None):
    path = Path(path)
    require(path.is_file() and not path.is_symlink(), "expected a regular file")
    raw = path.read_bytes()
    if expected is not None:
        require(sha(raw) == expected, "file digest mismatch")
    data = json.loads(raw, object_pairs_hook=unique)
    encode(data)  # reject non-finite numbers, even in nested fields
    return data


def write_once(path, data):
    path = Path(path)
    with tempfile.NamedTemporaryFile(dir=path.parent) as tmp:
        tmp.write(data)
        tmp.flush()
        os.fsync(tmp.fileno())
        os.link(tmp.name, path)


def fields(obj, names, optional=""):
    keys = set(names.split())
    require(isinstance(obj, dict) and keys <= obj.keys() <= keys.union(optional.split()), f"expected {names}")


def key(value):
    require(isinstance(value, str) and re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9._-]{0,127}", value), "invalid identifier")
    return value


def number(value):
    require(type(value) in (float, int) and math.isfinite(value), "invalid number")
    return value


def vector(values, size):
    require(isinstance(values, list) and len(values) == size and size > 0, "invalid dimension")
    return [number(v) for v in values]
