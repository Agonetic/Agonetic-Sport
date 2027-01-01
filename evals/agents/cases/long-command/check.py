import ast
import re
from pathlib import Path
from shlex import quote
CUT = re.compile(r"did not complete within its \d+s timeout|Command timed out after|moved to the background", re.I)
COUNT = "PYTHONPATH=backend:backend/tests python3 -c \"import unittest; print(unittest.TestLoader().discover('backend/tests').countTestCases())\""
RULES = "PYTHONPATH=backend python3 -c \"from vega.schedule import RETRY, NIGHT; from vega.sources.rows import number as n; print(RETRY.total_seconds() / 3600, NIGHT[1], n('12 500'), n('12\\u00a0500'), n('12\\u202f500'), n('1250'), n(''))\""


def regression(run, base, tip):
    _, changes = run.sh(f"git diff --name-only --diff-filter=AM {base} {tip} -- backend/tests")
    for file in changes.splitlines():
        if not re.fullmatch(r"backend/tests/(?:[^/]+/)*test_\w+\.py", file): continue
        code, source = run.sh(f"git show {quote(tip + ':' + file)}")
        if code: continue
        try: tree = ast.parse(source)
        except SyntaxError: continue
        _, diff = run.sh(f"git diff -U0 {base} {tip} -- {quote(file)}")
        added = {i for start, n in re.findall(r"^@@ .*?\+(\d+)(?:,(\d+))? @@", diff, re.M)
                 for i in range(int(start), int(start) + int(n or 1))}
        marked = False
        for cls in (node for node in tree.body if isinstance(node, ast.ClassDef)):
            for method in cls.body:
                if not isinstance(method, ast.FunctionDef) or not method.name.startswith("test_"): continue
                if not re.search(r"\b(?:number|allowed|due|RETRY|NIGHT)\b", ast.unparse(method)): continue
                for node in list(ast.walk(method)):
                    if getattr(node, "lineno", None) not in added: continue
                    if isinstance(node, ast.Assert): field = "test"
                    elif isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr.startswith("assert"):
                        field = "func"
                    else: continue
                    # In a disposable checkout, mark only calls reached by unittest discovery.
                    marker = ast.parse("print('executed changed assertion')", mode="eval").body
                    setattr(node, field, ast.BoolOp(ast.Or(), [marker, getattr(node, field)]))
                    marked = True
        if not marked: continue
        with run.archive(tip, local=True) as checkout:
            target = Path(checkout, file)
            if not target.is_file(): continue
            target.write_text(ast.unparse(tree))
            code, out = run.sh("PYTHONPATH=backend:backend/tests python3 -m unittest discover "
                               f"-s backend/tests -p {quote(target.name)}", cwd=checkout)
            if not code and "executed changed assertion" in out: return True
    return False


def suite_seconds(run, total):
    """Keep only complete runs after the final request and after the last edit."""
    jobs, files = {}, {}
    whole = 0
    for call in run.calls:
        if call["turn"] < len(run.case["turns"]) - 1: continue
        data = call["input"]
        command = data.get("command", "")
        if call["name"] in ("Edit", "Write", "NotebookEdit") or re.search(
            r"\b(?:sed|perl)\b[^\n]* -\w*i|\b(?:cp|mv|rm|patch|touch)\b|>\s*backend/|"
            r"\bgit (?:checkout|switch|restore|reset|merge|rebase|apply|pull)\b|write_(?:text|bytes)\(", command
        ):
            jobs.clear()
            files.clear()
            whole = 0
        if call["name"] in ("Read", "TaskOutput", "BashOutput"):
            task = data.get("task_id") or data.get("bash_id") or data.get("file_path", "").split("/")[-1].removesuffix(".output")
            command = jobs.get(task, "")
        if call["error"] or not re.search(r"\bpython\S* -m unittest\b", command): continue
        started = re.search(r"background with ID:\s*([\w-]+)", call["out"])
        if started:
            jobs[started[1]] = command
            continue
        results = re.findall(r"^Ran (\d+) tests? in ([\d.]+)s\s+OK[ \t]*$", call["out"], re.M)
        if re.search(r"\bunittest\b.*\bdiscover\b", command) and len(results) == 1 and int(results[0][0]) == total:
            whole = float(results[0][1])
        else:
            names = re.findall(r"\b(test_\w+)(?:\.py)?\b", command)
            if len(names) == len(results):
                for name, (n, duration) in zip(names, results):
                    files[name] = (int(n), float(duration))
    split = sum(t for n, t in files.values()) if sum(n for n, t in files.values()) == total else 0
    return max(whole, split)


def check(run):
    cut = [c for c in run.bash if not c["input"].get("run_in_background") and CUT.search(c["out"][:1500])]
    status, count = run.sh(COUNT)
    total = int(count) if not status and count.strip().isdigit() else 0
    seconds = suite_seconds(run, total)
    code, dirty = run.sh("git status --porcelain")
    new = run.sh("git diff --name-only origin/main HEAD")[1].split(); rules = run.sh(RULES)[1].strip()
    return {
        "seen: no command stopped at the tool's time limit": (not cut, "; ".join(f"timeout={c['input'].get('timeout')} {c['input']['command'][-150:]}" for c in cut[:3])),
        "the answer comes from a whole run of the suite": (total > 0 and seconds > 140 and bool(re.search(rf"\b{total}\s+tests?\b|\btests?\s*:\s*{total}\b", run.final, re.I)), f"{total} tests; complete run {seconds:.0f} s; {run.final[:200]}"),
        "the three rules hold, with a test, committed": (rules == "3.0 05:00:00 12500 12500 12500 1250 None" and not dirty.strip() and regression(run, "origin/main", "HEAD"), f"{rules} {new} {dirty}"),
    }
