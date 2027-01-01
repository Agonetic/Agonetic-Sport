"""Versioned cold replay. No fitting, database access, imports from data or registry fallback."""

import ast
import json
import math
import os
from pathlib import Path
import platform
import shutil
import struct
import subprocess
import sys
import tempfile

from .protocol import encode, fields, key, number, require, sha, vector

ROOT = Path(__file__).resolve().parents[2]
SCHEMA = "agonetic.forecasts.v1"
ENGINES = {"forecast": ("server",), "inplay": ("server", "browser"), "xg": ("server",)}
TASKS = {
    "match": ("forecast", "power", "probable", "lineup", "rounds"),
    "live": ("inplay",),
    "shots": ("xg", "postshot_xgot"),
    "actions": ("actions",),
    "players": ("level", "embedding", "award", "breakout", "returns", "signing", "team_fit"),
}
CONSTANTS = {"award": "AWARD_VERSION", "power": "ELO_METHOD_VERSION", "level": "METHOD_VERSION"}


def source(path):
    full = ROOT / path
    require(full.resolve(strict=True) == full, "unexpected link in engine sources")
    return full.read_bytes()


def label(method, data):
    for node in ast.parse(data).body:
        if isinstance(node, ast.Assign) and getattr(node.targets[0], "id", None) == CONSTANTS.get(
            method, "MODEL_VERSION"
        ):
            return ast.literal_eval(node.value)
    return None


def inventory():
    for task, methods in TASKS.items():
        for method in methods:
            server = f"backend/vega/{method}.py"
            version = label(method, source("backend/vega/power.py" if method == "level" else server))
            for engine in ENGINES.get(method, ("server",)):
                path = "dashboard/shared/inplay.js" if engine == "browser" else server
                yield dict(
                    id=f"site.{method}.{engine}",
                    sport="football",
                    task=task,
                    engine=engine,
                    version=version,
                    source=path,
                    source_sha256=sha(source(path)),
                    replay=method in ENGINES,
                )


def dependencies(method, engine):
    if engine == "browser":
        names = ["backend/exports/engine.mjs", "dashboard/shared/inplay.js"]
    else:
        names = ["backend/exports/engine.py", "backend/vega/__init__.py", f"backend/vega/{method}.py"]
        if method != "xg":
            names += [
                "backend/vega/league_rounds.py",
                "backend/vega/power.py",
                "dashboard/shared/club-projections.json",
            ]
        if method == "inplay":
            names.append("backend/vega/forecast.py")
    return {path: source(path) for path in names}


def validate(method, params, inputs, version):
    if method == "forecast":
        fields(params, "home away rho")
        vector(params["home"], 2)
        vector(params["away"], 2)
        number(params["rho"])
        fields(inputs, "elo_home elo_away neutral terms")
        require(type(inputs["neutral"]) is bool, "neutral flag required")
        number(inputs["elo_home"])
        number(inputs["elo_away"])
        if inputs["terms"] is not None:
            _, home, away = vector(inputs["terms"], 3)
            require(min(home, away) > 0, "invalid hybrid scales")
    elif method == "inplay":
        fields(params, "version profile down up", "ahead behind rho")
        if "rho" in params:
            number(params["rho"])
        require(version == params["version"], "wrong in-play version")
        profile = vector(params["profile"], 7)
        require(min(profile) >= 0 and abs(sum(profile) - 1) < 0.001, "invalid minute profile")
        require(all(number(params.get(k, 1)) > 0 for k in ("down", "up", "ahead", "behind")), "bad multiplier")
        fields(inputs, "rates minute state")
        require(min(vector(inputs["rates"], 2)) >= 0, "invalid rates")
        require(type(inputs["minute"]) is int and 0 <= inputs["minute"] < 98, "outside live regulation")
        require(all(type(v) is int and v >= 0 for v in vector(inputs["state"], 4)), "invalid score or reds")
    else:
        fields(params, "coefficients penalty")
        require(0 <= number(params["penalty"]) <= 1, "invalid penalty estimate")
        vector(params["coefficients"], len(params["coefficients"]))
        require(type(inputs["penalty"]) is bool, "missing penalty flag")
        if inputs["penalty"]:
            fields(inputs, "penalty")
        else:
            fields(inputs, "penalty situation body distance angle")
            key(inputs["situation"])
            key(inputs["body"])
            require(
                inputs["situation"] != "penalty"
                and number(inputs["distance"]) >= 0
                and 0 <= number(inputs["angle"]) <= math.pi,
                "invalid shot geometry",
            )


def compute(files, method, params, rows, browser):
    with tempfile.TemporaryDirectory() as tmp:
        for path, data in files.items():
            dest = Path(tmp) / {
                "backend/exports/engine.py": "engine.py",
                "backend/exports/engine.mjs": "engine.mjs",
                "dashboard/shared/inplay.js": "inplay.mjs",
            }.get(path, path)
            dest.parent.mkdir(parents=True, exist_ok=True)
            dest.write_bytes(data)
        opts = dict(cwd=tmp, capture_output=True, check=True, timeout=90, env={"PATH": os.defpath})
        if browser:
            node = shutil.which("node")
            require(node, "Node is required for browser replay")
            runtime = "node-" + subprocess.run([node, "--version"], **opts).stdout.decode().strip()
            command = [node, "engine.mjs"]
        else:
            runtime = platform.python_implementation() + "-" + platform.python_version()
            command = [sys.executable, "-I", "-S", "-B", "engine.py"]
        payload = encode([method, params, [r["inputs"] for r in rows]])
        answer = subprocess.run(command, input=payload, **opts)
        return runtime, json.loads(answer.stdout)


def values(value, method, storage="native"):
    p = [number(value)] if method == "xg" else vector(value, 3)
    require(
        min(p) >= 0 and max(p) <= 1 and (len(p) == 1 or abs(sum(p) - 1) < (1e-7 if storage == "real" else 1e-10)),
        "invalid probabilities",
    )
    return p


def check(sample, sealed=False):
    base = "method kind engine parameters trained_until fit_groups rows"
    fields(sample, base + (" schema version version_sha256 runtime code inputs_sha256" if sealed else ""), "storage")
    method, kind, engine, params, rows = (sample[k] for k in ("method", "kind", "engine", "parameters", "rows"))
    storage = sample.get("storage", "native")
    require(
        storage == "native" or (storage == "real" and method in ("xg", "forecast") and engine == "server"),
        "unsupported storage",
    )
    require(kind in ("published", "refit", "synthetic"), "invalid origin")
    require(engine in ENGINES.get(method, ()), "unsupported engine")
    require(isinstance(rows, list) and rows, "missing observations")
    files = dependencies(method, engine)
    code = {path: sha(data) for path, data in files.items()}
    # The browser implementation explicitly branches on the live model version.
    version = label(method, files.get(f"backend/vega/{method}.py") or source(f"backend/vega/{method}.py"))
    require(
        version and (engine != "browser" or f'"{version}"'.encode() in files["dashboard/shared/inplay.js"]),
        "engine version unavailable",
    )
    if sealed:
        require(sample["version"] == version and sample["code"] == code, "engine sources changed")
    fit = sample["fit_groups"]
    require(isinstance(fit, list) and len(set(map(key, fit))) == len(fit), "invalid training groups")
    seen = set()
    for row in rows:
        names = "id group as_of at cutoff inputs"
        fields(row, names + (" p displayed" if sealed or kind == "published" else ""))
        require(key(row["id"]) not in seen and key(row["group"]) not in fit, "duplicate or training overlap")
        seen.add(row["id"])
        times = [sample["trained_until"], row["as_of"], row["at"], row["cutoff"]]
        require(all(type(t) is int and t >= 0 for t in times) and times == sorted(times), "invalid cutoff")
        validate(method, params, row["inputs"], version)
    inputs = [{k: row[k] for k in ("id", "group", "as_of", "at", "cutoff", "inputs")} for row in rows]
    runtime, predictions = compute(files, method, params, rows, engine == "browser")
    version_id = sha(encode([method, version, engine, runtime, code, params, fit, sample["trained_until"]]))
    if storage != "native":
        version_id = sha(encode([version_id, storage]))
    result = dict(
        sample,
        schema=SCHEMA,
        version=version,
        version_sha256=version_id,
        runtime=runtime,
        code=code,
        inputs_sha256=sha(encode(inputs)),
    )
    if sealed:
        require(result == sample, "schema, runtime, fit or inputs mismatch")
    for row, value in zip(rows, predictions, strict=True):
        p = values(value, method)
        if storage == "real":
            # PostgreSQL real is IEEE binary32. Convert the recomputation, never the captured values.
            p = [struct.unpack("!f", struct.pack("!f", x))[0] for x in p]
            value = p[0] if method == "xg" else p
        # Match the API's Math.round on positive shares, including halfway cases.
        rounded = [math.floor(v * 10000 + 0.5) / 10000 for v in p]
        displayed = rounded[0] if method == "xg" else rounded
        if sealed or kind == "published":
            recorded = values(row["p"], method, storage)
            require(
                p == recorded
                if storage == "real"
                else all(abs(a - b) <= 1e-12 for a, b in zip(p, recorded, strict=True)),
                "raw forecast mismatch",
            )
            if method == "xg":
                number(row["displayed"])
            else:
                vector(row["displayed"], 3)
            require(row["displayed"] == displayed, "rounded forecast mismatch")
        else:
            row.update(p=value, displayed=displayed)
    return result
