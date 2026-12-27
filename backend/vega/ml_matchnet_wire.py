"""The native candidates of MatchNet 5.1 on disk: one claim per match and horizon, sealed before the scheduler reads them."""

from contextlib import contextmanager
import fcntl
import hashlib
import json
import os
from pathlib import Path
from uuid import UUID


def encode(value):
    return json.dumps(value, sort_keys=True, allow_nan=False, separators=(",", ":")).encode()


def sync_directory(path):
    fd = os.open(path, os.O_RDONLY | os.O_DIRECTORY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def opportunity_ledger(root, replacement_id):
    """A fixed child of the configured ledger, never a path from the caller."""
    if replacement_id is None:
        return Path(root)
    if not isinstance(replacement_id, str) or str(UUID(replacement_id)) != replacement_id:
        raise ValueError("Invalid replacement opportunity")
    folder = Path(root) / ("opportunity-" + replacement_id)
    if folder.is_symlink():
        raise ValueError("Unsafe ledger directory")
    return folder


def candidate_path(ledger, mid, horizon):
    name = hashlib.sha256(encode([mid, horizon])).hexdigest()
    return Path(ledger) / ".pending" / "records" / (name + ".json")


@contextmanager
def claim(ledger, mid, horizon):
    """Serialize a single EFS key across task replacement, including quarantine."""
    path = candidate_path(ledger, mid, horizon)
    for folder in (path.parents[2], path.parents[1], path.parent):
        if folder.is_symlink():
            raise ValueError("Unsafe ledger directory")
        if not folder.exists():
            folder.mkdir(mode=0o700, parents=True, exist_ok=True)
            sync_directory(folder.parent)
    fd = os.open(path.with_suffix(".lock"), os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        yield path
    finally:
        os.close(fd)


def seal_candidate(path):
    # Both names are private. A kill before this rename leaves the original
    # exclusive child output discoverable by the next authenticated recovery.
    os.replace(path, path.with_suffix(".ready"))
    sync_directory(path.parent)


def run_candidate(ledger, data, release, invoke):
    """Only the scheduler can promote this candidate after signed S3 read-back."""
    mid, horizon = data["match_id"], data["horizon"]
    with claim(ledger, mid, horizon) as path:
        if any(
            p.exists() or p.is_symlink()
            for p in (path, path.with_suffix(".ready"), ledger / "records" / path.name)
        ):
            raise FileExistsError("Recover the existing native publication first")
        private = path.parents[1]
        if (private / "inputs").is_symlink():
            raise ValueError("Unsafe candidate inputs")
        digest = hashlib.sha256(encode(data)).hexdigest()
        source = ledger / "inputs" / (digest + ".json")
        if source.exists():
            # The scheduler already wrote the canonical input atomically.
            # Let frozen archived() verify the same inode, even on a retry.
            (private / "inputs").mkdir(exist_ok=True)
            try:
                os.link(source, private / "inputs" / source.name)
            except FileExistsError:
                pass
        record = invoke(private)
        expected = encode(dict(record=record, sha256=hashlib.sha256(encode(record)).hexdigest())) + b"\n"
        with path.open("rb") as stream:
            if (
                stream.read() != expected
                or record.get("archive") != digest
                or record.get("release") != release
                or record.get("status") != "issued"
                or record.get("match_id") != mid
                or record.get("horizon") != horizon
            ):
                raise ValueError("Incomplete or mismatched native candidate")
            os.fsync(stream.fileno())
        seal_candidate(path)
        return record


# The CLI does not expose a feature digest. Use #506's array encoding and the
# released feature builder in the same pinned runtime. Never hash a placeholder.
FEATURE_DIGEST = """
import hashlib, json, sys
from pathlib import Path
from programs.p02_vega_matchnet.v5_1 import shadow
root = Path.cwd()
shadow.validate_release(root, sys.argv[1])
source = Path(sys.argv[2]).read_bytes()
if hashlib.sha256(source).hexdigest() != sys.argv[3]:
    raise ValueError("input changed")
data = json.loads(source)
features = shadow.observations(root, data, shadow.read(root, "predictor.pkl"))
digest = hashlib.sha256()
for key, arr in sorted(features.items()):
    digest.update(shadow.encode([key, str(arr.dtype), arr.shape, arr.tolist()]))
print(json.dumps(digest.hexdigest()))
"""
