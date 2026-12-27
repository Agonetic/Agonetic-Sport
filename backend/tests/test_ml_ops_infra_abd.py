"""The service logins and the evidence archive of the forecast ledger.

An absent password must not create or rotate a service. Refuse elevated,
cross-group or directly privileged logins even on re-provisioning. Exercise
the actual login session, both admission overloads and the evaluator boundary.

An S3 winner is permanent. A retry must distinguish absence, denied reads,
transport damage and a divergent winner. A new valid S3 checksum cannot
authenticate a changed receipt, input or daily digest. Mirror only verified
bytes, preserving the original publication clock after a failed transaction.
"""

import base64
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
import hashlib
import io
import json
import os
from pathlib import Path
import sys
import threading
import unittest
from unittest.mock import patch
from uuid import uuid4

from botocore.exceptions import ClientError
import psycopg

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "backend"))
sys.path.insert(0, str(ROOT / "backend/tests"))

from test_db_guardrails import READABLE, EVALUATOR
from test_ml_prospective_ledger import ProspectiveLedgerFixture
from vega import migrate, ml_archive as archive, ml_ledger as ledger
from vega.ml_registry import canonical_manifest_bytes as wire

ROLES = ("release_admin", "observation_collector", "inference", "writer", "evaluator", "receipt_verifier")
BUCKET = "vega-immutable-test"
DSN = os.getenv("VEGA_V2_AGG_TEST_DSN")


def checksum(raw):
    return base64.b64encode(hashlib.sha256(raw).digest()).decode("ascii")


class S3:
    """Single-part S3 with independent service checksums and immutable versions."""

    def __init__(self):
        self.lock = threading.Lock()
        self.objects = {}
        self.puts = []
        self.reads = []

    def put_object(self, *, Bucket, Key, Body, IfNoneMatch, ChecksumSHA256, ChecksumAlgorithm):
        assert Bucket == BUCKET and IfNoneMatch == "*"
        # Object Lock requires the SDK algorithm header when there is no Content-MD5.
        assert ChecksumAlgorithm == "SHA256"
        assert ChecksumSHA256 == checksum(Body)
        with self.lock:
            self.puts.append(Key)
            if Key in self.objects:
                raise ClientError({"Error": {"Code": "PreconditionFailed"},
                                   "ResponseMetadata": {"HTTPStatusCode": 412}}, "PutObject")
            self.objects[Key] = dict(data=Body, ChecksumSHA256=ChecksumSHA256, VersionId=uuid4().hex)
            return dict(VersionId=self.objects[Key]["VersionId"], ChecksumSHA256=ChecksumSHA256)

    def get_object(self, *, Bucket, Key, ChecksumMode):
        assert Bucket == BUCKET and ChecksumMode == "ENABLED"
        self.reads.append(Key)
        if Key not in self.objects:
            raise ClientError({"Error": {"Code": "NoSuchKey"},
                               "ResponseMetadata": {"HTTPStatusCode": 404}}, "GetObject")
        response = self.objects[Key].copy()
        data = response.pop("data")
        return dict(response, Body=io.BytesIO(data), ContentLength=len(data))

    def tamper(self, key, data):
        self.objects[key].update(data=data, ChecksumSHA256=checksum(data))


class ArchiveTests(unittest.TestCase):
    def setUp(self):
        self.client = S3()
        self.until = datetime.now(timezone.utc) + timedelta(days=30)
        self.store = archive.S3ReceiptArchive(
            BUCKET, client=self.client, secret=b"s"*32, key_id="k")

    def test_create_once_even_on_race_and_verify_the_winner(self):
        key = "receipts/exp/2026-42/T60/matchnet_v51.json"
        with ThreadPoolExecutor(max_workers=4) as pool:
            list(pool.map(lambda _: self.store.put(key, b"first"), range(8)))
        version = self.client.objects[key].copy()
        self.assertEqual(len(self.client.puts), 8)
        self.assertEqual(self.client.reads, [key]*8)
        self.assertEqual(self.store.uri(key), f"s3://{BUCKET}/{key}")
        with self.assertRaises(archive.ArchiveConflictError):
            self.store.put(key, b"second")
        self.assertEqual(self.client.objects[key], version)
        self.client.objects[key]["data"] = b"corrupt"
        with self.assertRaises(archive.ArchiveIntegrityError):
            self.store.put(key, b"first")
        del self.client.objects[key]["ChecksumSHA256"]
        with self.assertRaises(archive.ArchiveIntegrityError):
            self.store.read(key)

    def test_missing_is_distinct_from_denied_and_failed_uploads(self):
        key = "daily-digests/2027-01-03.json"
        with self.assertRaises(FileNotFoundError):
            self.store.read(key)
        for method, code in (("get_object", "AccessDenied"), ("put_object", "SlowDown"),
                             ("put_object", "ConditionalRequestConflict")):
            error = ClientError({"Error": {"Code": code}}, method)
            with patch.object(self.client, method, side_effect=error), self.assertRaises(ClientError):
                if method == "get_object":
                    self.store.read(key)
                else:
                    self.store.put(key, b"x")
        for bad in ("", "a//b", "/a", "a/..", "a/./b", "a\\b", "a\nb"):
            with self.assertRaises(ValueError):
                self.store.put(bad, b"x")
        self.assertFalse(self.client.objects)

    def test_release_input_and_daily_digest_have_independent_bindings(self):
        manifest = b'{"version":"5.1"}'
        pin = hashlib.sha256(manifest).hexdigest()
        archive.archive_release_artifact(self.store, pin, "release.json", manifest, expected_sha256=pin)
        name = "programs/p02_vega_matchnet/v5_1/shadow.py"
        archive.archive_release_artifact(self.store, pin, name, b"source",
                                         expected_sha256=hashlib.sha256(b"source").digest())
        self.assertEqual(self.store.read(f"releases/{pin}/{name}"), b"source")
        with self.assertRaises(archive.ArchiveIntegrityError):
            archive.archive_release_artifact(self.store, "0"*64, "release.json", manifest, expected_sha256=pin)
        with self.assertRaises(archive.ArchiveIntegrityError):
            archive.archive_release_artifact(self.store, pin, name, b"bad", expected_sha256=pin)
        sha, uri = archive.archive_input(self.store, {"fixture": 9})
        self.assertEqual(uri, f"s3://{BUCKET}/inputs/{sha.hex()}.json")
        day = self.until.date()
        payload = dict(date=day.isoformat(), issue_count=0, entries=[])
        digest = archive.write_daily_digest(self.store, payload)
        key = f"daily-digests/{day}.json"
        self.assertEqual(digest, archive.verify_daily_digest(self.store, day, expected_sha256=digest["digest_sha256"]))
        with self.assertRaises(archive.ArchiveIntegrityError):
            archive.verify_daily_digest(self.store, day, expected_sha256="0"*64)
        raw = self.client.objects[key]["data"]
        doc = json.loads(raw)
        self.client.tamper(key, wire(dict(doc, issue_count=1, entries=[{}])))
        with self.assertRaises(archive.ArchiveIntegrityError):
            archive.verify_daily_digest(self.store, day)
        self.client.tamper(key, raw + b" ")
        with self.assertRaises(archive.ArchiveIntegrityError):
            archive.verify_daily_digest(self.store, day)


class ServiceLogins(ProspectiveLedgerFixture):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.passwords = {f"V2_ML_{role.upper()}_PASSWORD": uuid4().hex for role in ROLES}
        cls.logins = [f"vega_v2_ml_{role}" for role in ROLES]
        if cls.db.execute("SELECT FROM pg_roles WHERE rolname=ANY(%s)", (cls.logins,)).fetchone():
            raise RuntimeError("Use a disposable cluster without existing ML logins")
        for login in cls.logins:
            cls.addClassCleanup(cls.db.execute, f"DROP ROLE IF EXISTS {login}")

    def connect(self, role):
        return psycopg.connect(DSN, user=f"vega_v2_ml_{role}",
                               password=self.passwords[f"V2_ML_{role.upper()}_PASSWORD"], autocommit=True)

    def test_a_opt_in_then_rotate_with_exact_effective_privileges(self):
        def existing():
            return [r[0] for r in self.db.execute(
                "SELECT rolname FROM pg_roles WHERE rolname=ANY(%s)", (self.logins,))]

        self.assertEqual(migrate.ensure_logins(self.db, {"V2_ML_WRITER_PASSWORD": ""}), [])
        self.assertEqual(existing(), [])
        self.assertEqual(migrate.ensure_logins(self.db, {"V2_ML_INFERENCE_PASSWORD": uuid4().hex}),
                         ["vega_v2_ml_inference"])
        self.assertEqual(existing(), ["vega_v2_ml_inference"])
        self.db.execute("ALTER ROLE vega_v2_ml_inference NOINHERIT")
        self.assertEqual(migrate.main(dict(self.passwords, V2_MIGRATION_DATABASE_URL=DSN)), 0)
        self.assertCountEqual(migrate.ensure_logins(self.db, self.passwords), self.logins)
        total = sum(migrate.CONNECTION_LIMITS.values())
        for role, name in zip(ROLES, self.logins):
            group = "vega_ml_" + role
            with self.subTest(role=role), self.connect(role) as conn:
                flags = conn.execute("""SELECT current_user,session_user,rolinherit,rolconnlimit,rolsuper,
                    rolcreaterole,rolcreatedb,rolreplication,rolbypassrls FROM pg_roles WHERE rolname=current_user""").fetchone()
                self.assertEqual(flags, (name, name, True, 2, False, False, False, False, False))
                total += flags[3]
                self.assertEqual(conn.execute("""SELECT current_setting('work_mem'), current_setting('jit'),
                    current_setting('max_parallel_workers_per_gather')""").fetchone(), ("8MB", "off", "0"))
                self.assertEqual(conn.execute("""SELECT rolname,pg_has_role(oid,'USAGE') FROM pg_roles
                    WHERE rolname<>current_user AND pg_has_role(oid,'MEMBER')""").fetchall(), [(group, True)])
                self.assertEqual(conn.execute("""SELECT has_function_privilege(
                    'ml_shadow.admit_forecast_issue(bytea)','EXECUTE'),has_function_privilege(
                    'ml_shadow.admit_forecast_issue(ml_shadow.forecast_issues)','EXECUTE')""").fetchone(),
                    (role == "receipt_verifier", role == "writer"))
                for table in sorted(READABLE[EVALUATOR] | {"ml_shadow.receipt_keys"}):
                    query = f"SELECT * FROM {table} LIMIT 0"
                    if table in READABLE[group]:
                        conn.execute(query)
                    else:
                        with self.assertRaises(psycopg.errors.InsufficientPrivilege, msg=query):
                            conn.execute(query)
        self.assertLessEqual(total, 200)
        self.assertFalse(self.db.execute("SELECT has_schema_privilege('vega_read','ml_shadow','USAGE')").fetchone()[0])
        self.assertFalse(self.db.execute("""SELECT FROM pg_class WHERE relnamespace='ml_shadow'::regnamespace
            AND has_table_privilege('vega_read',oid,'SELECT,INSERT,UPDATE,DELETE')""").fetchone())

    def test_b_drift_fails_closed_even_for_noninherited_grants(self):
        migrate.ensure_logins(self.db, self.passwords)
        for statement in (
            "GRANT vega_collect TO vega_v2_ml_writer WITH INHERIT FALSE",
            "GRANT vega_calc TO vega_ml_inference",
            "ALTER ROLE vega_v2_ml_evaluator CREATEROLE",
            "GRANT SELECT(home) ON core.match_odds TO vega_v2_ml_inference",
        ):
            with self.subTest(statement=statement), self.db.transaction(force_rollback=True):
                self.db.execute(statement)
                with self.assertRaises(migrate.LoginsRefused):
                    migrate.ensure_logins(self.db, self.passwords)

    def test_c_signed_s3_publication_lost_mirror_replay_and_settlement_digest(self):
        migrate.ensure_logins(self.db, self.passwords)
        s3 = S3()
        self.archive = archive.S3ReceiptArchive(BUCKET, client=s3, key_id="local-test", secret=self.secret)
        args = self.challenger(self.opportunity("J2"))
        with self.connect("writer") as writer:
            prepared = ledger.prepare_forecast(writer, **args)
        publication = ledger.publish_external_forecast(prepared, archive=self.archive)
        key = publication["receipt_key"]

        def mirror(conn):
            return ledger.reconcile_archived_receipt_to_ledger(conn, archive=self.archive, receipt_key=key)

        with self.connect("receipt_verifier") as verifier:
            with verifier.transaction(force_rollback=True):
                self.assertEqual(mirror(verifier)["status"], "reconciled")
            raw = self.archive.read(key)
            envelope = json.loads(raw)
            for changed in (dict(envelope, signature="ff"*32), dict(envelope, unsigned=True)):
                s3.tamper(key, wire(changed))
                with self.assertRaises(archive.ArchiveIntegrityError):
                    mirror(verifier)
            s3.tamper(key, raw)
            source = "inputs/" + args["input_manifest_sha256"].hex() + ".json"
            original = self.archive.read(source)
            s3.tamper(source, b"{}")
            with self.assertRaises(archive.ArchiveIntegrityError):
                mirror(verifier)
            s3.tamper(source, original)
            result = mirror(verifier)
            self.assertEqual(result["status"], "reconciled")
            self.assertEqual(result["issued_at"], publication["issued_at"])
            self.assertEqual(result["receipt_sha256"], publication["receipt_sha256"])
            self.assertEqual(mirror(verifier)["status"], "duplicate_noop")
        with self.connect("evaluator") as evaluator:
            ledger.verify_deterministic_replay(evaluator, archive=self.archive, issue_id=result["issue_id"],
                                               replayed_grid=args["grid"], tol=0.)
            self.assertIn("replay-results/" + result["receipt_sha256"].hex() + ".json", s3.objects)
            day = result["issued_at"].date()
            digest = ledger.export_daily_ledger_digest(evaluator, for_date=day, archive=self.archive)
            self.assertEqual(digest, archive.verify_daily_digest(self.archive, day))


if __name__ == "__main__":
    unittest.main()
