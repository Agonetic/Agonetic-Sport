"""Offline Deploy fixtures: the tree and package inputs, and captured calls from the stand-ins (GH157/GH158).

`copy_tree` copies the files git would export from this checkout (tracked and untracked-not-ignored, under backend,
infra and dashboard: the uncommitted change under test included, node_modules and caches left out); `Repo` makes a
temporary git repository of them, so that the real deploy.sh exports a real commit with `git archive`.
VEGA_DEPLOY_TREE names another git tree to deploy instead (its files as git would export them; the tests and their
stand-ins stay this checkout's): the product files before a change, to show the tests red against them.
"""
import atexit
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import zipfile

ROOT = Path(__file__).resolve().parents[2]
SOURCE = Path(os.environ.get("VEGA_DEPLOY_TREE") or ROOT)
PARTS = ("backend", "infra", "dashboard")


def machine_host():
    """This machine as a workstation's Deploy names it (FAILURE_MODES_OPTIMISATIONS.md GH157-u, GH157-af): (its short
    host name, that name and the first 10 hex digits of the SHA-256 of its machine identity — Linux's /etc/machine-id,
    32 hex digits not all zero; macOS's IOPlatformUUID, a UUID not null — when it has one, else the short name)."""
    short = subprocess.run(["hostname", "-s"], capture_output=True, text=True).stdout.strip() or "unknown"
    ident = ""
    if Path("/etc/machine-id").is_file():
        value = Path("/etc/machine-id").read_text().strip().lower()
        ident = value if re.fullmatch(r"[0-9a-f]{32}", value) and value.strip("0") else ""
    elif Path("/usr/sbin/ioreg").exists():
        out = subprocess.run(["/usr/sbin/ioreg", "-rd1", "-c", "IOPlatformExpertDevice"], capture_output=True, text=True).stdout
        found = re.search(r'"IOPlatformUUID" = "([^"]*)"', out)
        value = (found.group(1) if found else "").upper()
        ident = value if re.fullmatch(r"[0-9A-F]{8}-[0-9A-F]{4}-[0-9A-F]{4}-[0-9A-F]{4}-[0-9A-F]{12}", value) and value.replace("-", "").strip("0") else ""
    return short, f"{short}-{hashlib.sha256(ident.encode()).hexdigest()[:10]}" if ident else short


def tracked(root=ROOT):
    out = subprocess.run(["git", "ls-files", "-z", "--cached", "--others", "--exclude-standard", "--", *PARTS], cwd=root,
                         capture_output=True, check=True).stdout.decode()
    return sorted({p for p in out.split("\0") if p and (root / p).is_file() and "__pycache__" not in p})


def copy_tree(dest, root=ROOT):
    dest = Path(dest)
    for rel in tracked(root):
        target = dest / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(root / rel, target)
    return dest


def git(cwd, *args, env=None):
    base = {"PATH": os.environ.get("PATH", "/usr/bin:/bin"), "HOME": str(cwd), "GIT_CONFIG_NOSYSTEM": "1",
            "GIT_AUTHOR_NAME": "deploy test", "GIT_AUTHOR_EMAIL": "deploy-test@example.invalid",
            "GIT_COMMITTER_NAME": "deploy test", "GIT_COMMITTER_EMAIL": "deploy-test@example.invalid"}
    done = subprocess.run(["git", *args], cwd=cwd, env={**base, **(env or {})}, capture_output=True, text=True)
    if done.returncode:
        raise AssertionError(done.stderr)
    return done.stdout.strip()


_ORIGINAL = []


def original():
    """This tree committed once per process; every Repo is a clone of it (2 000 files are copied and hashed once)."""
    if not _ORIGINAL:
        tmp = Path(tempfile.mkdtemp(prefix="vega-deploy-tree-"))
        atexit.register(shutil.rmtree, tmp, ignore_errors=True)
        copy_tree(tmp / "tree", SOURCE)
        git(tmp / "tree", "init", "-q", "-b", "main")
        git(tmp / "tree", "add", "-A")
        git(tmp / "tree", "commit", "-q", "-m", "this tree")
        _ORIGINAL.append(tmp / "tree")
    return _ORIGINAL[0]


class Repo:
    """A temporary repository holding this tree; `commit` records the files as they are and gives the commit.

    Its first commit is the process's (`original`), whose objects it borrows (--shared): its own commits stay its own."""

    def __init__(self, path):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        source = original()
        git(self.path.parent, "clone", "-q", "--shared", str(source), str(self.path))
        git(self.path, "remote", "remove", "origin")
        self.head = git(self.path, "rev-parse", "HEAD")

    def write(self, rel, text, mode=None):
        target = self.path / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(text)
        if mode is not None:
            target.chmod(mode)

    def remove(self, rel):
        (self.path / rel).unlink()

    def commit(self, message):
        git(self.path, "add", "-A")
        git(self.path, "commit", "-q", "--allow-empty", "-m", message)
        self.head = git(self.path, "rev-parse", "HEAD")
        return self.head

    def checkout(self, commit):
        git(self.path, "checkout", "-q", commit)
        self.head = commit


class DecisionRepo:
    """Small commit history for the component selector, without copying the checkout."""

    def __init__(self, path, source):
        self.path = path
        self.script = str(source / "infra/aws/deploy_components.py")
        git(self.path.parent, "init", "-q", "-b", "main", str(path))
        (path / "backend").mkdir()
        (path / "backend/Dockerfile.dockerignore").write_text("*\n!backend/vega/**\n")
        self.live = subprocess.run([sys.executable, self.script, "live-digest"], cwd=path, check=True,
                                   capture_output=True, text=True).stdout.strip()

    def commit(self, path, text):
        target = self.path / path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(text)
        git(self.path, "add", ".")
        git(self.path, "commit", "-q", "-m", path)
        return git(self.path, "rev-parse", "HEAD")

    def decide(self, deployed, target, *flags, legacy=False):
        result = subprocess.run(
            [sys.executable, self.script, "decide", "--git-dir", str(self.path / ".git"), "--target", target,
             "--deployed-all", deployed, "--deployed-api", deployed, "--deployed-worker", deployed,
             "--deployed-alerts", deployed, "--deployed-live-sha", "" if legacy else self.live, "--deploy-grants", "3", *flags],
            cwd=self.path, capture_output=True, text=True,
        )
        if result.returncode:
            raise AssertionError(result.stderr)
        key, _, component = result.stdout.partition("\n")[0].partition("=")
        if key != "AUTO_COMPONENT" or not component:
            raise AssertionError(f"missing component decision: {result.stdout!r}")
        return component, result.stdout


def docker_ready(executable):
    return bool(executable) and subprocess.run([executable, "info"], capture_output=True, timeout=60).returncode == 0


def deploy_functions(script, *names):
    """The named shell functions, extracted from the script under test in caller order."""
    bodies = []
    for name in names:
        found = re.search(rf"(?m)^{re.escape(name)}\(\) \{{.*?\n\}}", script, re.S)
        if not found:
            raise AssertionError(f"{name}() missing from deploy.sh")
        bodies.append(found.group(0))
    return "\n".join(bodies)


def run_ecs_wait(script, *, cwd=None, **env):
    """Run an extracted ECS wait with the caller's scripted aws or call function."""
    return subprocess.run(["bash", "-c", script], cwd=cwd, capture_output=True, text=True, timeout=15,
                          env={"PATH": f"{Path(sys.executable).parent}:/usr/bin:/bin", **env})


def read_calls(tmp):
    log = tmp / "calls.log"
    return [json.loads(line) for line in log.read_text().splitlines()] if log.exists() else []


def option_values(argv, flag):
    """Values after the first occurrence of flag, up to the next option."""
    for value in argv[argv.index(flag) + 1:]:
        if value.startswith("--"):
            break
        yield value


def stack_parameters(argv):
    overrides = {}
    for pair in option_values(argv, "--parameter-overrides"):
        key, _, value = pair.partition("=")
        overrides[key] = value
    return overrides


class CapturedRun:
    def __init__(self, done, calls, state):
        self.code, self.out, self.err, self.calls, self.state = done.returncode, done.stdout, done.stderr, calls, state
        self.log = done.stdout + done.stderr

    def aws(self, service, op):
        return [c["argv"] for c in self.calls if c["tool"] == "aws" and c["argv"][:2] == [service, op]]

    def deployments(self, stack):
        return [a for a in self.aws("cloudformation", "deploy") if a[a.index("--stack-name") + 1] == stack]


def write_package(root, kind, handler, *, certificate=None):
    folder = root / kind
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / "tmp.zip"
    with zipfile.ZipFile(path, "w", compression=zipfile.ZIP_DEFLATED) as z:
        z.writestr("index.mjs", handler)
        if certificate is not None:
            z.writestr("rds-ca.pem", certificate)
    raw = path.read_bytes()
    digest = hashlib.sha256(raw).hexdigest()
    final = folder / f"{digest}.zip"
    path.replace(final)
    return {"filename": final.name, "path": f"{kind}/{final.name}", "sha256": digest, "size": len(raw)}


def package_bundle(root, commit, *, handlers=None, certificate="CERT\n"):
    """Build the four deploy placeholders by default, or supplied handlers for offline verification."""
    if handlers is None:
        handlers = {
            kind: f"export async function handler() {{ return {{ statusCode: 404, ok: false, code: 'NOT_CONFIGURED' }}; }}\n// {kind}\n"
            for kind in ("api", "live", "account-front", "account-store")
        }
    packages = {}
    for kind, code in handlers.items():
        cert = certificate if kind in ("api", "account-store") else None
        packages[kind] = write_package(root, kind, code, certificate=cert)
    manifest = {"schema": 1, "commit": commit, "packages": packages}
    (root / "manifest.json").write_text(json.dumps(manifest, indent=2))
    return packages
