"""Atomic private trials. A recorded decision here never grants public serving permissions."""

import hashlib
import subprocess
import tempfile
import math
from pathlib import Path
import re
import sqlite3
from statistics import fmean
import time

from ..exports.protocol import encode, fields, key, number, read, require, sha, unique, vector
from ..exports.snapshot import check, SCHEMA, values
import json


def pin(value):
    require(isinstance(value, str) and re.fullmatch(r"[a-f0-9]{64}", value), "invalid digest")
    return value


def stage(payload, artifact):
    fields(
        payload,
        "schema model training_attempt evaluation artifact_sha256 candidate_sha256 snapshot "
        "panel_sha256 baseline baseline_version task gain interval min_gain min_groups groups decision use "
        "trained_until excluded_groups excluded_ids after publisher_sha256",
    )
    require(payload["schema"] == "agonetic.shadow.v1" and payload["use"] == "shadow", "shadow permission only")
    for field in (
        "artifact_sha256",
        "candidate_sha256",
        "snapshot",
        "panel_sha256",
        "baseline_version",
        "publisher_sha256",
    ):
        pin(payload[field])
    for field in ("excluded_ids", "excluded_groups"):
        require(
            isinstance(payload[field], list) and payload[field] and all(pin(v) for v in payload[field]),
            "missing exclusions",
        )
    for field in ("training_attempt", "evaluation", "model"):
        key(payload[field])
    require(not payload["model"].startswith("site."), "reserved model")
    require(
        payload["baseline"] in ("site.forecast.server", "site.inplay.server", "site.inplay.browser", "site.xg.server"),
        "unknown baseline",
    )
    require(payload["task"] == ("shot.v1" if payload["baseline"] == "site.xg.server" else "match.v1"), "wrong task")
    require(
        all(type(payload[f]) is int for f in ("min_groups", "groups", "trained_until", "after"))
        and 2 <= payload["min_groups"] <= payload["groups"]
        and 0 <= payload["trained_until"] <= payload["after"],
        "invalid bounds",
    )
    low, high = vector(payload["interval"], 2)
    require(
        payload["decision"] == "meets_criterion"
        and 0 <= number(payload["min_gain"]) < low <= high
        and number(payload["gain"]) > payload["min_gain"],
        "insufficient final evidence",
    )
    verify_weights(payload, artifact)
    return dict(
        state="shadow",
        artifact=str(Path(artifact).absolute()),
        after=payload["after"],
        selected=payload["baseline_version"],
        manifest=payload,
        pending=None,
        history=[],
        seen=[],
        groups=[],
    )


def verify_weights(payload, artifact):
    path = Path(artifact)
    require(path.is_file() and not path.is_symlink() and path.stat().st_size > 0, "missing weights")
    with path.open("rb") as stream:
        require(hashlib.file_digest(stream, "sha256").hexdigest() == payload["artifact_sha256"], "artifact mismatch")


def verify_publication(spec, batch, publisher, signature):
    data = Path(publisher).read_bytes()
    require(sha(data) == spec["publisher_sha256"], "wrong publication key")
    with tempfile.TemporaryDirectory() as tmp:
        pub = Path(tmp) / "publisher.pem"
        pub.write_bytes(data)
        result = subprocess.run(
            ["openssl", "dgst", "-sha256", "-verify", str(pub), "-signature", signature],
            input=encode(batch),
            capture_output=True,
            timeout=20,
        )
        require(result.returncode == 0, "invalid publication signature")


def index(rows, columns):
    require(isinstance(rows, list) and rows, "no observations")
    result = {}
    for row in rows:
        fields(row, columns)
        uid = key(row["id"])
        require(uid not in result, "duplicate observation")
        result[uid] = row
    return result


def pair(desk, snapshot, sha256, predictions, publisher, signature):
    require(desk["state"] in ("shadow", "approved") and not desk["pending"], "not accepting new forecasts")
    spec = desk["manifest"]
    batch = check(read(snapshot, sha256), sealed=True)
    require(
        batch["schema"] == SCHEMA and batch["kind"] == "published" and sha(encode(batch)) == sha256,
        "publication required",
    )
    require(
        batch["version_sha256"] == spec["baseline_version"]
        and f"site.{batch['method']}.{batch['engine']}" == spec["baseline"],
        "baseline changed, reevaluate",
    )
    verify_publication(spec, batch, publisher, signature)
    candidate = read(predictions)
    fields(candidate, "artifact_sha256 target rows")
    require(
        candidate["artifact_sha256"] == spec["artifact_sha256"] and candidate["target"] == batch["inputs_sha256"],
        "wrong weights or information set",
    )
    forecasts = index(candidate["rows"], "id at p")
    require(set(forecasts) == {r["id"] for r in batch["rows"]}, "coverage differs")
    withheld = set(spec["excluded_groups"] + desk["groups"])
    seen = set(spec["excluded_ids"] + desk["seen"])
    groups = set()
    pairs = []
    for row in batch["rows"]:
        uid, group = row["id"], sha(encode(row["group"]))
        require(
            group not in withheld and sha(encode(uid)) not in seen and row["as_of"] > desk["after"], "reused history"
        )
        groups.add(group)
        proposed = forecasts[uid]
        require(type(proposed["at"]) is int and proposed["at"] == row["at"], "time mismatch")
        pairs.append(
            dict(
                id=uid,
                cutoff=row["cutoff"],
                group=group,
                reference=values(row["p"], batch["method"], batch.get("storage", "native")),
                candidate=values(proposed["p"], batch["method"]),
            )
        )
    require(len(groups) >= spec["min_groups"], "insufficient independent shadow groups")
    desk["seen"].extend(sha(encode(r["id"])) for r in pairs)
    desk["groups"].extend(sorted(groups))
    desk["pending"] = dict(snapshot=sha256, predictions=sha(encode(candidate)), pairs=pairs)


def settle(desk, results):
    require(desk["state"] in ("shadow", "approved") and desk["pending"], "no paired forecasts")
    pending = desk["pending"]
    raw = read(results)
    observed = index(raw, "id settled_at y")
    require(set(observed) == {r["id"] for r in pending["pairs"]}, "incomplete outcomes")
    gains = []
    for row in pending["pairs"]:
        outcome = observed[row["id"]]
        y = outcome["y"]
        require(type(outcome["settled_at"]) is int and outcome["settled_at"] > row["cutoff"], "early outcome")
        require(type(y) is int and 0 <= y < (2 if len(row["reference"]) == 1 else 3), "invalid outcome")

        def loss(probabilities):
            p = probabilities[y] if len(probabilities) > 1 else probabilities[0] if y else 1 - probabilities[0]
            return -math.log(min(1 - 1e-12, max(1e-12, p)))

        gains.append(loss(row["reference"]) - loss(row["candidate"]))
    gain = fmean(gains)
    desk["after"] = max(r["settled_at"] for r in observed.values())
    desk["last_gain"] = gain
    desk["last_results"] = sha(encode(raw))
    desk["pending"] = None
    if gain <= desk["manifest"]["min_gain"]:
        desk["state"] = "drift" if desk["state"] == "approved" else "failed"
        desk["selected"] = desk["manifest"]["baseline_version"]
    elif desk["state"] == "shadow":
        desk["state"] = "passed"


def transition(desk, action, args):
    if action in ("pair", "approve", "settle"):
        verify_weights(desk["manifest"], desk["artifact"])
    if action == "pair":
        pair(desk, **args)
    elif action == "settle":
        settle(desk, **args)
    elif action == "approve":
        require(desk["state"] == "passed", "passing shadow trial required")
        desk.update(state="approved", approved_by=key(args["by"]), selected=desk["manifest"]["artifact_sha256"])
    elif action == "rollback":
        require(desk["state"] != "rolled_back", "already rolled back")
        desk.update(state="rolled_back", pending=None, selected=desk["manifest"]["baseline_version"])


def apply(store, release, action, **args):
    pin(release)
    root = Path(store).expanduser().absolute()
    root.mkdir(mode=0o700, parents=True, exist_ok=True)
    require(not root.is_symlink() and not root.stat().st_mode & 0o077, "use a private directory (mode 700)")
    path = root / "shadow.sqlite"
    require(not path.is_symlink(), "invalid journal link")
    db = sqlite3.connect(path, timeout=30)
    try:
        db.execute("BEGIN IMMEDIATE")
        db.execute("CREATE TABLE IF NOT EXISTS trials(id TEXT PRIMARY KEY, digest TEXT, data BLOB)")
        row = db.execute("SELECT digest,data FROM trials WHERE id=?", (release,)).fetchone()
        if action == "stage":
            require(not row, "already staged")
            desk = stage(read(args["manifest"], release), args["artifact"])
        else:
            require(row and sha(row[1]) == row[0], "missing or corrupt trial")
            desk = json.loads(row[1], object_pairs_hook=unique)
            pending = desk["pending"]
            transition(desk, action, args)
        if action != "status":
            event = dict(action=action, state=desk["state"], time=time.time(), previous=row[0] if row else None)
            if action == "pair":
                event.update(snapshot=desk["pending"]["snapshot"], predictions=desk["pending"]["predictions"])
            if action == "settle":
                event.update(snapshot=pending["snapshot"], results=desk["last_results"], gain=desk["last_gain"])
            if action == "approve":
                event.update(by=desk["approved_by"])
            desk["history"].append(event)
            raw = encode(desk)
            db.execute("INSERT OR REPLACE INTO trials VALUES(?,?,?)", (release, sha(raw), raw))
        db.commit()
        return dict(
            release=release,
            state=desk["state"],
            selected=desk["selected"],
            scope="private",
            pending=bool(desk["pending"]),
            history=desk["history"],
        )
    finally:
        db.close()
