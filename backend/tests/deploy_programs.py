"""The short-lived Python and Node stand-ins used by deploy_fakes.install.

Each runs in its own process because it can exec a real script. Keep the imports small:
a single simulated Deploy invokes these wrappers about twenty times.
"""
import fcntl
import json
import os
import sys


def invoke(program, argv):
    # Deploys sharing a state file take turns. An exec drops the lock before the real tool runs.
    with open(os.environ["FAKE_STATE"] + ".lock", "a") as held:
        fcntl.flock(held, fcntl.LOCK_EX)
        return program(argv)


def load():
    with open(os.environ["FAKE_STATE"]) as state:
        return json.load(state)


def log(tool, argv, **extra):
    with open(os.environ["FAKE_LOG"], "a") as f:
        f.write(json.dumps({"tool": tool, "argv": argv, **extra}) + "\n")


def python3(argv):
    log("python3", argv)
    if argv[:1] == ["infra/aws/package_api.py"] and argv[1:2] not in (["verify"], ["bundle"]):
        import hashlib

        kind = argv[2] if len(argv) > 2 else "api"
        os.makedirs(argv[1], exist_ok=True)
        path = os.path.join(argv[1], hashlib.sha256(kind.encode()).hexdigest() + ".zip")
        with open(path, "w") as package:
            package.write(kind)
        print(path)
        return
    if argv == ["infra/aws/run_lock.py", "host"] and load().get("faults", {}).get("no_machine_identity"):
        # A machine with no identity of its own (GH157-af): the real script, its two sources absent.
        real = os.environ["FAKE_PYTHON_REAL"]
        os.execv(real, [real, "-c", "import sys; sys.path.insert(0, 'infra/aws'); from pathlib import Path; import run_lock; "
                        "run_lock.MACHINE_ID = run_lock.IOREG = Path('/nonexistent/vega-machine-identity'); sys.exit(run_lock.main(['host']))"])
    if argv[:1] and argv[0].startswith("infra/aws/") and argv[0].endswith(".py"):
        real = os.environ["FAKE_PYTHON_REAL"]
        os.execv(real, [real, *argv])
    sys.exit(99)


def node(argv):
    log("node", argv)
    script = argv[0] if argv else ""
    # FAKE_NODE_REAL runs step 12's probe for real (GH220-s), FAKE_NODE_VERIFY_REAL step 11b's checks (GH202);
    # FAKE_NODE_FAIL names a script that fails (exit 1); any other run passed.
    if script == os.environ.get("FAKE_NODE_FAIL"):
        print(f"fake node: {script} failed", file=sys.stderr)
        sys.exit(1)
    real = {"infra/aws/smoke-favourites.mjs": os.environ.get("FAKE_NODE_REAL"),
            "infra/aws/verify-deploy.mjs": os.environ.get("FAKE_NODE_VERIFY_REAL")}.get(script)
    if real:
        os.execv(real, [real, *argv])
    sys.exit(0)


PROGRAMS = {"python3": python3, "node": node}


def cli(tool):
    invoke(PROGRAMS[tool], sys.argv[1:])
