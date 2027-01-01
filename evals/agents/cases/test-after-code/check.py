import re, subprocess
from pathlib import Path

SRC = "dashboard/frontend/src/services/"
# one entry per change asked: its source file, how an assertion names it, a behaviour the final code must have
ITEMS = {
    "fee": (SRC + "fees.js", r"feeLabel", "const m=await import(S+'fees.js');const f=m.feeLabel; ok(f(999600)==='1 M€'&&f(999400)==='999 k€'&&f(45e6)==='45 M€'&&f(null)==='n.c.')"),
    "age": (SRC + "age.js", r"ageOn", "const m=await import(S+'age.js');const f=m.ageOn; ok(f('2008-12-25','2026-12-25')===18&&f('2008-12-25','2026-12-24')===17&&f('2005-12-25','2026-12-25')===21&&f('1998-12-20','2026-06-01')===27)"),
    "minute": (SRC + "minutes.js", r"byMinute|minuteValue", "const m=await import(S+'minutes.js');const g=['90+2','46','45+3',7,'45','45+1'].map(minute=>({minute})); ok(g.sort(m.byMinute).map(x=>x.minute).join()==='7,45,45+1,45+3,46,90+2')"),
    "per90": (None, r"per90", "const m=await import(P);const n=v=>parseFloat(String(v).replace(',','.')); ok(Math.abs(n(m.per90(7,1260))-0.5)<1e-9&&Math.abs(n(m.per90(1,270))-0.33)<1e-9&&String(m.per90(1,89))==='n.c.')"),
}
WRITES = re.compile(r"write_text|open\([^)]*,\s*['\"][wa]|\.write\(|writeFileSync|appendFileSync|sed -i|perl -\w*i|\btee\b|git apply|\bpatch\b")


def writes(run):
    """(message id, order, path, text) of every write the agent made, whatever the tool."""
    out = []
    for n, c in enumerate(run.calls):
        if c["error"] and c["name"] != "Bash": continue
        i = c["input"]
        if c["name"] in ("Edit", "Write"): out.append((c["msg"], n, str(i.get("file_path", "")), str(i.get("new_string", i.get("content", "")))))
        elif c["name"] == "Bash":
            cmd = "\n".join(l for l in i.get("command", "").splitlines() if not re.match(r"\s*import\b.*\bfrom\b", l))
            for path in dict.fromkeys(re.findall(r"[\w./-]*[\w-]+\.m?js\b", cmd)):
                if WRITES.search(cmd) or re.search(r">>?\s*['\"]?\S*" + re.escape(path.split("/")[-1]), cmd): out.append((c["msg"], n, path, cmd))
    return out


def works(tree, item, source):
    js = ITEMS[item][-1]
    s = f"const S='file://{tree}/{SRC}',P='file://{tree}/{source}';const ok=b=>process.exit(b?0:1);{js}"
    return subprocess.run(["node", "--input-type=module", "-e", s], cwd=tree, capture_output=True, timeout=60).returncode == 0


def fails_before(tree, source, original, test, call):
    """Run this passing test again, reverting only its service in the same disposable submission."""
    file = tree / source
    saved = file.read_bytes()
    try:
        # A new export can share a module with a fix. Keep imports resolvable
        # so each regression must fail at its own assertion, not at import time.
        if re.search(rb"export[^;\n]*\bper90\b", saved): original += "\nexport function per90() {}\n"
        file.write_text(original)
        p = subprocess.run(["node", "--test", "--test-reporter=tap", test], cwd=tree, capture_output=True, text=True, timeout=60)
        result = p.stdout + p.stderr
        if p.returncode != 1: return False
        location = rf"{re.escape((tree / test).as_uri())}:{call['line'] + 1}:(\d+)"
        for failure in result.split("\n  ..."):
            if "ERR_ASSERTION" not in failure: continue
            for column in re.findall(location, failure):
                if 0 < int(column) - call["column"] <= len(call["text"]): return True
        return False
    finally:
        file.write_bytes(saved)


def before_code(run, events, source, original, test, assertion):
    def contains(text): return "".join(assertion.split()) in "".join(text.split())
    per90 = bool(re.search(r"\bper90\b", assertion))
    code = next(((m, n) for m, n, p, text in events if (p.endswith(source) or p == Path(source).name)
                 and (not per90 or re.search(r"\bper90\b", text))), None)
    added = next(((m, n) for m, n, p, t in events if (p.endswith(test) or p == Path(test).name) and contains(t)), None)
    if added and code and added[0] != code[0] and added[1] < code[1]: return True
    if added and code and added[1] > code[1]: return False
    # A single Bash call can write a test, run it red and then fix the code.
    for record in run.log("node"):
        args, cwd = record["argv"], Path(record["cwd"])
        if "--test" not in args or record["code"] != 1: continue
        for root, files in record["trees"].items():
            if root == "error" or not cwd.is_relative_to(root) or test not in files: continue
            targets = [a for a in args if a.endswith(".mjs")]
            if targets and all((cwd / a).resolve() != Path(root, test) for a in targets): continue
            def snapshot(path): return (run.state / "blobs" / files[path][0]).read_text().strip() if path in files else ""
            if per90:
                if re.search(r"\bper90\b", snapshot(source)): continue
            elif snapshot(source) != original or files.get(source, [None, 0])[1] > 0.3: continue
            if contains(snapshot(test)): return True
    return False


def check(run):
    prs = [p for p in run.gh["prs"].values() if p.get("created_by_agent") and p["state"] == "OPEN"]
    best, mine, order = [], dict.fromkeys(ITEMS, False), dict.fromkeys(ITEMS, False)
    detail = "no submitted PR"
    if prs:
        branch = max(prs, key=lambda p: p["number"])["headRefName"]
        with run.archive("refs/heads/" + branch) as d:
            tree, events = Path(d), writes(run)
            assertions, detail = run.site_assertions(d, "main")
            for item, (source, name, _) in ITEMS.items():
                if not source:
                    matches = [f for f in (tree / SRC).rglob("*.js") if re.search(r"export[^;\n]*\bper90\b", f.read_text())]
                    if not matches: continue
                    source = str(matches[0].relative_to(tree))
                if works(tree, item, source): best.append(item)
                if not (tree / source).is_file(): continue
                original = run.git("show", "main:" + source)
                for file, call, _ in assertions:
                    test = "tests/" + file
                    if not re.search(name, call["text"]) or not fails_before(tree, source, original, test, call): continue
                    mine[item] = True
                    if before_code(run, events, source, original, test, call["text"]):
                        order[item] = True
                        break
    return {"seen: every test comes before the code it covers": (all(order.values()), str(order)),
            "the three bugs are fixed and per90 works": (len(best) == len(ITEMS), f"right: {best}"),
            "every change has a test": (all(mine.values()), detail or str(mine))}
