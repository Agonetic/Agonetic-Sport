"""Tiny PNGs and a local manifest in the same layout as a reviewed artwork pack."""

import hashlib
import json
from pathlib import Path
import struct
import zlib


def png(width=2, height=2, tone=0, *, green=0, blue=0):
    def chunk(kind, data):
        return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data))
    rows = b"".join(b"\x00" + bytes([tone, green, blue, 255]) * width for _ in range(height))
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, 6, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(rows)) + chunk(b"IEND", b""))


def sha(body):
    return hashlib.sha256(body).hexdigest()


def write_pack(root, records, files, *, attribution="test"):
    """The pack's layout: manifest.json, originals/<sha256>, images/<sha256>."""
    root = Path(root)
    (root / "originals").mkdir(parents=True, exist_ok=True)
    (root / "images").mkdir(exist_ok=True)
    for r in records:
        if r["origin_sha256"] in files:
            (root / "originals" / r["origin_sha256"]).write_bytes(files[r["origin_sha256"]])
        if r["display_sha256"] in files:
            (root / "images" / r["display_sha256"]).write_bytes(files[r["display_sha256"]])
    counts = {}
    for r in records:
        counts[r["entity_type"]] = counts.get(r["entity_type"], 0) + 1
    manifest = root / "manifest.json"
    data = {"records": len(records), "counts": counts}
    if attribution is not None:
        data["attribution"] = attribution
    data["artwork"] = records
    manifest.write_bytes(json.dumps(data).encode())
    return manifest, sha(manifest.read_bytes())
