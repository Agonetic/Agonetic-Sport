"""Verify a single FBref publication before any of its loaders can advance."""

import gzip
import hashlib
from pathlib import Path
import posixpath
import tarfile

import pyarrow.parquet as pq

from .catalog import FBREF_ASSETS, FBREF_FILE_LIMIT


class _LimitedReader:
    """Bound even skipped bytes and extended tar headers, not just output files."""

    def __init__(self, stream):
        self.stream = stream
        self.remaining = 768 * 1024**2

    def read(self, size):
        if size < 0 or size > self.remaining:
            raise ValueError("FBref archive exceeds decompression limit")
        data = self.stream.read(size)
        self.remaining -= len(data)
        return data


def verified_files(path: Path, folder: Path, companions: dict) -> dict:
    """Only materialize missing files, under fixed names in our private folder."""
    wanted = {"consolidated/" + name: name for name in FBREF_ASSETS}
    files = {}
    with gzip.open(path, "rb") as stream, tarfile.open(fileobj=_LimitedReader(stream), mode="r|") as archive:
        for count, member in enumerate(archive, 1):
            if count > 8192 or member.size < 0:
                raise ValueError("invalid FBref archive")
            normalized = posixpath.normpath(member.name).lstrip("/")
            if not normalized.startswith("consolidated/") or posixpath.basename(normalized) not in FBREF_ASSETS:
                continue
            name = wanted.pop(member.name, None)
            if (not name or member.type not in (tarfile.REGTYPE, tarfile.AREGTYPE)
                    or member.sparse is not None or not 0 < member.size <= FBREF_FILE_LIMIT):
                raise ValueError("invalid or duplicate FBref member")
            with archive.extractfile(member) as source:
                data = source.read(member.size)
            if len(data) != member.size:
                raise ValueError(f"short FBref member: {name}")
            digest = "sha256:" + hashlib.sha256(data).hexdigest()
            if name in companions:
                if companions[name] != (member.size, digest):
                    raise ValueError(f"FBref archive disagrees with {name}")
            else:
                target = folder / name
                target.write_bytes(data)
                with pq.ParquetFile(target) as parquet:
                    required = {"fbref_id"}
                    if name == "metadata.parquet":
                        required.update(("home_team", "away_team", "match_date"))
                    if not parquet.metadata.num_rows or not required.issubset(parquet.schema_arrow.names):
                        raise ValueError(f"unusable FBref member: {name}")
                files[name] = dict(path=str(target), size=member.size, sha256=digest)
        # tarfile stops at the first zero block. Require the second one and
        # consume the gzip trailer, including its length and checksum.
        padding = archive.fileobj.read(1024**2)
        if wanted or not 512 <= len(padding) < 1024**2 or padding.strip(b"\0"):
            raise ValueError("incomplete or trailing FBref archive")
    return files
