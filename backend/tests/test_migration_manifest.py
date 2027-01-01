"""Worker image comparison and argument handling without a registry."""
from contextlib import redirect_stderr, redirect_stdout
import io
from pathlib import Path
import sys
import tarfile
import unittest
from unittest.mock import call, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "infra/aws"))
from migration_manifest import Unreadable, main, manifest


class MigrationManifestTest(unittest.TestCase):
    def test_help_and_usage_do_not_read_images(self):
        for args, expected in (([], 2), (["--help"], 0)):
            with self.subTest(args=args), patch("migration_manifest.read") as read:
                out, err = io.StringIO(), io.StringIO()
                with redirect_stdout(out), redirect_stderr(err):
                    code = main(args)
                read.assert_not_called()
                self.assertIn("usage:", (err if expected else out).getvalue())
                self.assertEqual(code, expected)

    def test_candidate_and_shared_deployed_tags_are_each_read_at_most_once(self):
        candidate, deployed = "a" * 12, "b" * 12
        args = ["--registry", "local", "--candidate", candidate, f"ImageTag={candidate}"]
        out = io.StringIO()
        with patch("migration_manifest.read", return_value={("core", "one.sql"): "same"}) as read, redirect_stdout(out):
            self.assertEqual(main(args), 0)
            read.assert_not_called()
            self.assertEqual(main([*args, f"TaskImageTag={deployed}", f"Backfill={deployed}"]), 0)
        self.assertIn(f"ImageTag {candidate}: the candidate itself", out.getvalue())
        self.assertIn(f"TaskImageTag and Backfill {deployed}: the same files", out.getvalue())
        self.assertEqual(read.call_args_list, [call("local", "linux/arm64", tag) for tag in (candidate, deployed)])

    def test_links_in_migration_paths_are_reported_as_unreadable(self):
        links = (
            ("app/sql/001_core.sql", tarfile.SYMTYPE, "../shared/core.sql"),
            ("app/sql/001_core.sql", tarfile.LNKTYPE, "app/shared/core.sql"),
            ("app/account", tarfile.SYMTYPE, "shared/account"),
            ("app/panna/sql", tarfile.SYMTYPE, "../shared/sql"),
        )
        for name, kind, target in links:
            with self.subTest(path=name, type=kind):
                data = io.BytesIO()
                with tarfile.open(fileobj=data, mode="w") as archive:
                    sql = b"select 1;\n"
                    real = tarfile.TarInfo("app/shared/core.sql")
                    real.size = len(sql)
                    archive.addfile(real, io.BytesIO(sql))
                    linked = tarfile.TarInfo(name)
                    linked.type = kind
                    linked.linkname = target
                    archive.addfile(linked)
                with self.assertRaisesRegex(Unreadable, "migration.*link|migration.*ordinary"):
                    manifest(data.getvalue())
