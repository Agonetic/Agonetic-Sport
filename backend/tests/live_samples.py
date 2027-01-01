"""Closed input files for live-reader CLI scenarios."""
from contextlib import contextmanager
import json
from pathlib import Path
from tempfile import TemporaryDirectory


@contextmanager
def empty_replay(*, provider=None):
    """Omit the provider key for runs that use the replay adapter's default."""
    data = {"provider": provider} if provider is not None else {}
    with TemporaryDirectory() as folder:
        path = Path(folder) / "replay.json"
        path.write_text(json.dumps({**data, "fixtures": [], "snapshots": {}}), encoding="utf-8")
        yield str(path)
