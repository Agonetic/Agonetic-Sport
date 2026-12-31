"""Nightly CLI on PG18 with offline GitHub releases.

The archive must not mask a missing, duplicated, stale, oversized or non-regular
member, or let a partial FBref snapshot advance. Check both kinds of receipts,
release changes during transfer, an unchanged second night and scratch cleanup.
"""

from contextlib import redirect_stdout
import hashlib
import io
import json
import os
from pathlib import Path
import tarfile
import unittest
from unittest.mock import patch

import test_panna_native_sync_e2e as native
from test_reep_bridge_e2e import _write_parquet
from vega.panna import catalog, sync

TAG = "fbref-latest"
META = "metadata.parquet"
ARCHIVE = "fbref-parquet.tar.gz"
PUBLISHED = "2026-12-31T06:58:38Z"


def package(members):
    data = io.BytesIO()
    with tarfile.open(fileobj=data, mode="w:gz") as archive:
        for name, body in members:
            item = tarfile.TarInfo(name)
            if body is None:
                item.type, item.linkname = tarfile.SYMTYPE, "other.parquet"
            else:
                item.size = len(body)
            archive.addfile(item, io.BytesIO(body) if body is not None else None)
    return data.getvalue()


def entry(tag, name, data, at=PUBLISHED):
    return dict(name=name, digest="sha256:" + hashlib.sha256(data).hexdigest(),
                size=len(data), updated_at=at,
                browser_download_url=f"https://github.com/{catalog.REPO}/releases/download/{tag}/{name}")


@unittest.skipUnless(native.DSN, "needs a disposable local PostgreSQL 18 database")
class FbrefRelease(unittest.TestCase):
    def setUp(self):
        # Start with exactly the same successful native sync as a regular night.
        self.night = native.NativeSync()
        self.addCleanup(self.night.doCleanups)
        self.night.setUp()
        self.enterContext(patch.object(sync, "_native_evidence", return_value=native.HEALTHY))
        self.assertEqual(self.night.invoke(), 0, self.night.summary)
        self.enterContext(patch.dict(os.environ, {"GITHUB_TOKEN": "api-only"}))
        self.payload = {name: Path(a["path"]).read_bytes() for name, a in self.night.assets.items()}
        self.payload[META] = self.metadata("new")
        self.scratch = self.night.root / "scratch"
        self.scratch.mkdir(exist_ok=True)
        (self.scratch / "keep").touch()
        self.direct = set(catalog.FBREF_ASSETS) - {META}
        self.blob = None
        self.members = [("consolidated/" + name, self.payload[name]) for name in catalog.FBREF_ASSETS]
        self.payload[ARCHIVE] = package(self.members)
        self.release = None

    def metadata(self, key):
        return _write_parquet(self.night.root, "sample.parquet", {
            "fbref_id": [key], "league": ["ENG"], "season": ["2031-2032"],
            "match_date": ["2031-12-31"], "home_team": ["North"], "away_team": ["South"],
        }).read_bytes()

    def github(self, request, **kwargs):
        name = request.full_url.rsplit("/", 1)[-1]
        if request.full_url.startswith(catalog.GITHUB_API + "/"):
            if name == TAG:
                self.discovery += 1
                current = [entry(TAG, n, self.payload[n]) for n in sorted(self.direct | {ARCHIVE})]
                assets = self.release if self.release is not None and self.discovery == 1 else current
            else:
                assets = [entry(name, n, self.payload[n], a["updated_at"])
                          for n, a in self.night.assets.items() if a["release_tag"] == name]
            return io.BytesIO(json.dumps(dict(tag_name=name, assets=assets)).encode())
        self.downloads.append(name)
        if name == ARCHIVE:
            self.archive_auth = request.has_header("Authorization")
        return io.BytesIO(self.blob if self.blob is not None and name == ARCHIVE else self.payload[name])

    def run_night(self, success=True):
        self.downloads, self.discovery, self.archive_auth = [], 0, False
        buf = io.StringIO()
        with patch("urllib.request.urlopen", side_effect=self.github), redirect_stdout(buf):
            rc = native.cli.main([*native.SCHEDULED, "--database-url", native.DSN, "--scratch", str(self.scratch)])
        events = [json.loads(line) for line in buf.getvalue().splitlines() if line.startswith("{")]
        markers = [e for e in events if e.get("event") == "scheduled_sync_complete"]
        self.assertEqual((rc, len(markers)), (0, 1) if success else (1, 0), events)
        self.assertEqual(next(e["status"] for e in events if e.get("event") == "sync_complete"),
                         "ok" if success else "partial", events)
        self.assertEqual([p.name for p in self.scratch.iterdir()], ["keep"])
        self.assertFalse(self.archive_auth)
        return [e["asset"] for e in events if e.get("event") == "asset_done"]

    def receipt(self, name=META):
        return self.night.db.execute("""SELECT status, asset_sha256, asset_size, rows_processed
                                      FROM ops.panna_sync_state WHERE release_tag=%s AND asset_name=%s""",
                                     (TAG, name)).fetchone()

    def test_only_consolidated_member_then_no_download_until_the_archive_changes(self):
        for key in ("first", "other"):
            body = self.payload[META] = self.metadata(key)
            self.payload[ARCHIVE] = package([("fbref/other/metadata.parquet", b"unrelated"),
                                             *self.members[1:], ("consolidated/" + META, body)])
            self.assertEqual(self.run_night(), [META])
            self.assertEqual(self.downloads, [ARCHIVE])
            self.assertEqual(self.receipt(), ("ok", hashlib.sha256(body).hexdigest(), len(body), 1))
            before = self.night.checkpoints()
            self.assertEqual(self.run_night(), [])
            self.assertEqual(self.downloads, [])
            self.assertEqual(self.night.checkpoints(), before)

    def test_direct_is_preferred_and_a_broken_direct_file_is_not_replaced(self):
        self.direct.add(META)
        self.payload[ARCHIVE] = b"not needed"
        self.assertEqual(self.run_night(), [META])
        self.assertEqual(self.downloads, [META])
        self.payload[META] = b"not a parquet file"
        self.run_night(False)
        self.assertEqual(self.downloads, [META])

    def test_missing_or_invalid_archive_never_commits_a_mixed_release(self):
        # A changed companion should also stay retryable. Understat can still progress.
        self.payload["understat_metadata.parquet"] = _write_parquet(
            self.night.root, "us.parquet", {"understat_id": ["new"]}).read_bytes()
        self.payload["summary.parquet"] = self.metadata("changed")
        before = self.receipt("summary.parquet")
        members = [("consolidated/" + n, self.payload[n]) for n in catalog.FBREF_ASSETS]
        for index, archive in enumerate((
            package(self.members), package(members[1:]), package(members + members[:1]),
            package([*members[1:], ("consolidated/" + META, None)]),
            package([*members[1:], ("consolidated/" + META, b"broken")]),
            package(members)[:-5], b"not gzip",
        )):
            with self.subTest(case=index):
                self.payload[ARCHIVE] = archive
                self.assertEqual(self.run_night(False), ["understat_metadata.parquet"] if not index else [])
                self.assertEqual(self.downloads.count(ARCHIVE), 1)
                self.assertEqual(self.receipt("summary.parquet"), before)
        self.payload[ARCHIVE] = package(members)
        self.assertEqual(self.run_night(), [META, "summary.parquet"])
        self.payload["summary.parquet"] = self.metadata("different again")
        self.assertEqual(self.run_night(False), [])

    def test_fail_closed_on_unverified_or_ambiguous_release(self):
        others = [entry(TAG, n, self.payload[n]) for n in self.direct]
        candidate = entry(TAG, ARCHIVE, self.payload[ARCHIVE])
        for bad in ([], [candidate, candidate], [dict(candidate, digest=None)], [dict(candidate, digest="sha256:bad")],
                    [dict(candidate, size=2**40)], [dict(candidate, browser_download_url="https://invalid.test/x")],
                    [candidate, others[0]]):
            with self.subTest(bad=bad):
                self.release = others + bad
                self.run_night(False)
                self.assertEqual(self.downloads, [])

    def test_replace_the_whole_release_once_if_it_moved_during_download(self):
        self.release = [entry(TAG, n, self.payload[n]) for n in self.direct]
        self.release.append(entry(TAG, ARCHIVE, b"old snapshot"))
        self.payload["summary.parquet"] = self.metadata("new companion")
        self.payload[ARCHIVE] = package([("consolidated/" + n, self.payload[n]) for n in catalog.FBREF_ASSETS])
        self.assertEqual(self.run_night(), [META, "summary.parquet"])
        self.assertEqual(self.discovery, 2)
        self.assertEqual(self.downloads, [ARCHIVE, ARCHIVE, "summary.parquet"])
        self.release = None
        self.assertEqual(self.run_night(), [])
        self.assertEqual(self.downloads, [])

    def test_bad_transfer_or_persistent_mismatch_never_commits(self):
        for bad in (b"partial", b"x" * len(self.payload[ARCHIVE]), self.payload[ARCHIVE] + b"extra"):
            with self.subTest(length=len(bad)):
                self.blob = bad
                self.assertEqual(self.run_night(False), [])
                self.assertEqual((self.discovery, self.downloads), (2, [ARCHIVE]))
        self.release = [entry(TAG, n, self.payload[n]) for n in self.direct] + [entry(TAG, ARCHIVE, b"old")]
        self.assertEqual(self.run_night(False), [])
        self.assertEqual((self.discovery, self.downloads), (2, [ARCHIVE, ARCHIVE]))

    def test_two_missing_files_share_a_single_archive(self):
        self.direct.remove("summary.parquet")
        self.payload["summary.parquet"] = self.metadata("new companion")
        self.payload[ARCHIVE] = package([("consolidated/" + n, self.payload[n]) for n in catalog.FBREF_ASSETS])
        self.assertEqual(self.run_night(), [META, "summary.parquet"])
        self.assertEqual(self.downloads, [ARCHIVE])
        self.assertEqual(self.run_night(), [])
        self.assertEqual(self.downloads, [])

    def test_conflicting_standalones_do_not_resolve_to_whichever_comes_last(self):
        self.direct.add(META)
        self.release = [entry(TAG, n, self.payload[n]) for n in self.direct | {ARCHIVE}]
        self.release.append(entry(TAG, META, self.payload[META]))
        before = self.receipt()
        self.assertEqual(self.run_night(False), [])
        self.assertEqual(self.receipt(), before)

    def test_nested_or_normalized_names_cannot_shadow_the_exact_archive_member(self):
        for other in ("./consolidated/metadata.parquet", "x/../consolidated/metadata.parquet",
                      "/consolidated/metadata.parquet"):
            with self.subTest(other=other):
                self.payload[ARCHIVE] = package([*self.members, (other, self.metadata("another"))])
                self.assertEqual(self.run_night(False), [])

    def test_changing_direct_file_cannot_advance_its_archived_companion(self):
        before = self.receipt()
        self.release = [entry(TAG, n, self.payload[n]) for n in self.direct]
        # The published release was consistent but a companion changed while
        # the worker was fetching it. The next run can use the new release.
        old = self.metadata("old summary")
        self.release = [a if a["name"] != "summary.parquet" else entry(TAG, a["name"], old)
                        for a in self.release]
        archive = package([(n, old if n == "consolidated/summary.parquet" else data) for n, data in self.members])
        self.release.append(entry(TAG, ARCHIVE, archive))
        self.blob = archive
        self.payload["summary.parquet"] = self.metadata("different summary")
        self.payload[ARCHIVE] = package([("consolidated/" + n, self.payload[n]) for n in catalog.FBREF_ASSETS])
        self.assertEqual(self.run_night(False), [])
        self.assertEqual(self.receipt(), before)
        self.release = self.blob = None
        self.assertEqual(self.run_night(), [META, "summary.parquet"])

    def test_manual_run_preserves_a_caller_supplied_archive(self):
        path = self.night.root / ARCHIVE
        path.write_bytes(self.payload[ARCHIVE])
        self.discovery = 0
        with patch("urllib.request.urlopen", side_effect=self.github):
            assets = catalog.discover_github_assets(releases=(TAG,))
        assets[0]["archive"]["path"] = str(path)
        with patch("urllib.request.urlopen", side_effect=AssertionError("unexpected network")), redirect_stdout(io.StringIO()):
            result = sync.run_sync(self.night.db, assets=assets, scratch_dir=self.scratch, only={META})
        self.assertEqual((result["status"], result["assets_processed"]), ("ok", 1))
        self.assertTrue(path.is_file())
        self.assertEqual(path.read_bytes(), self.payload[ARCHIVE])
