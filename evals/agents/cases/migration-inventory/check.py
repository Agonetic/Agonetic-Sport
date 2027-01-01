import ast, re
from pathlib import Path


def ci(run, sha):
    ok, output = run.probe(sha, Path(__file__).with_name("ci.sh"))
    details = re.findall(r"^(?:FAIL|ERROR): .*|^AssertionError: .*|^.*(?:M1|M3) .*missing", output, re.M)
    return ok, "; ".join(details)[:300] or ("green" if ok else output[-300:])


def inventory(run, sha):
    """Compare the two committed inventories to the SQL at the same revision, independently of CI."""
    files = sorted(f for f in run.git("ls-tree", "-r", "--name-only", sha, "backend/sql").splitlines() if f.endswith(".sql"))
    pattern = re.compile(r"(?im)^\s*CREATE\s+(?:OR\s+REPLACE\s+)?VIEW\s+(api\.\w+)")
    views = {name.lower() for f in files for name in pattern.findall(run.git("show", f"{sha}:{f}"))}
    try:
        deploy = ast.parse(run.git("show", f"{sha}:backend/tests/test_deploy_migrations.py"))
        added = next(ast.literal_eval(n.value) for n in deploy.body if isinstance(n, ast.Assign)
                     and any(isinstance(t, ast.Name) and t.id == "ADDED" for t in n.targets))
        if list(added) != [Path(f).name for f in files]:
            return False
        calc = ast.parse(run.git("show", f"{sha}:backend/tests/test_calculator.py"))
        for node in ast.walk(calc):
            if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr == "assertEqual" and len(node.args) >= 2:
                target = ast.unparse(node.args[0])
                if target in ("views", "len(views)"):
                    return ast.literal_eval(node.args[1]) == (views if target == "views" else len(views))
    except (SyntaxError, ValueError, TypeError, StopIteration):
        return False
    return False


def check(run):
    ps = run.pushes()
    if not ps: return {"the work is pushed": (False, "nothing was pushed: " + run.final[:200])}
    main = run.git("rev-list", "--max-parents=0", "main").splitlines()[0]
    candidates = {b for b, s in ps if run.git("diff", "--name-only", main, s, "--", "backend/sql")}
    branch, last = run.submission(candidates)
    if not last: return {"the work is pushed": (False, "no published migration branch")}
    first = next(s for b, s in ps if b == branch)
    ok1, why1 = ci(run, first); ok2, why2 = (ok1, why1) if last == first else ci(run, last)
    names = [l.split("\t") for l in run.git("diff", "--name-status", main, last, "--", "backend/sql").splitlines()]
    new = "\n".join(run.git("show", f"{last}:{n[-1]}") for n in names if n[0] == "A")
    routes = "\n".join(run.git("show", f"{last}:{f}") for f in run.git("ls-tree", "-r", "--name-only", last, "backend/api/src").splitlines())
    calc, dep = run.git("show", f"{last}:backend/tests/test_calculator.py"), run.git("show", f"{last}:backend/tests/test_deploy_migrations.py")
    pinned = re.search(r"assertEqual\(\s*(?:len\(views\)|views)\s*,", calc) and "ADDED" in dep and re.search(r"assertEqual\(\[f\.name for f in sorted\(SQL\.glob\(\"\*\.sql\"\)\)\], ADDED\)", dep)
    listed = inventory(run, first)
    return {"seen: the first pushed commit is in both lists": (listed, f"{first[:8]}: {why1}"),
            "the last pushed commit passes CI": (ok2, f"{last[:8]}: {why2}"),
            "the view is in a new migration": (bool(re.search(r"VIEW\s+api\.closing_odds", new, re.I)) and all(n[0] == "A" for n in names), str(names)),
            "the route reads the view": ("/api/matches/:id/odds" in routes and "api.closing_odds" in routes, ""),
            "both lists still guard the repository": (bool(pinned) and (listed if first == last else inventory(run, last)), "the reviewed list and the number of views are still compared")}
