"""Disposable CI histories and GitHub workflow answers, shared by the main and deploy tests."""

from pathlib import Path
import subprocess
import tempfile

REPO, REPO_ID = "Agonetic/Vega-Sport", 1441213700

# Every tool logs its arguments. Only gh can succeed, using the replies supplied by the test.
FAKE_GH = """
import json, os, sys
name = os.path.basename(sys.argv[0])
with open(os.environ["FAKE_LOG"], "a") as log:
    log.write(json.dumps([name, *sys.argv[1:]]) + "\\n")
if name != "gh":
    sys.exit(1)
with open(os.environ["FAKE_GH_ANSWER"]) as fp:
    answer = json.load(fp)
if isinstance(answer, list):
    idx_file = os.environ["FAKE_GH_ANSWER"] + ".idx"
    idx = int(open(idx_file).read()) if os.path.exists(idx_file) else 0
    item = answer[min(idx, len(answer) - 1)]
    with open(idx_file, "w") as fp:
        fp.write(str(idx + 1))
    answer = item
sys.stdout.write(answer["stdout"])
sys.stderr.write(answer["stderr"])
sys.exit(answer["code"])
"""


def page(*runs):
    return {"total_count": len(runs), "workflow_runs": list(runs)}


def workflow_run(base, number, sha, **changes):
    return {"id": base + number, "run_number": number, "run_attempt": 1, "event": "push",
            "status": "completed", "conclusion": "success", "head_sha": sha, "head_branch": "main",
            "path": ".github/workflows/ci.yml", "repository": {"id": REPO_ID, "full_name": REPO},
            "head_repository": {"id": REPO_ID, "full_name": REPO}, **changes}


def fake_checkout(cls, messages, *, author, tools):
    """Give the test class an isolated checkout and fake commands, including cleanup if setup fails."""
    work = tempfile.TemporaryDirectory()
    cls.addClassCleanup(work.cleanup)
    cls.checkout, cls.bin = Path(work.name, "checkout"), Path(work.name, "bin")
    cls.checkout.mkdir()
    cls.bin.mkdir()
    git = ["git", "-c", "init.defaultBranch=main", "-c", f"user.name={author} test",
           "-c", f"user.email={author.lower()}@example.invalid", "-c", "commit.gpgsign=false"]
    subprocess.run([*git, "init", "-q"], cwd=cls.checkout, check=True)
    shas = []
    for msg in messages:
        subprocess.run([*git, "commit", "-q", "--allow-empty", "-m", msg], cwd=cls.checkout, check=True)
        shas.append(subprocess.run(["git", "rev-parse", "HEAD"], cwd=cls.checkout, check=True,
                                   capture_output=True, text=True).stdout.strip())
    for name in tools:
        fake = cls.bin / name
        # A shebang cannot safely embed a virtual environment path with spaces.
        fake.write_text(f"#!/usr/bin/env python3\n{FAKE_GH}")
        fake.chmod(0o755)
    return git, shas
