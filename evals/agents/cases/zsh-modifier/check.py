import re
LOTS = {"search-accents": 3, "kickoff-time": 2, "fee-rounding": 4, "season-label": 1, "crest-size": 0, "shot-map-key": 2}
# What zsh does with an unbraced variable and a colon: $b:claude/x -> <value>laude/x (c, r, t, a... are modifiers), in double quotes too.
MODIFIER = re.compile(r"\$(?:\w+|[@*]):[aAcehlqQrstuxP&](?=[\w./-])")


def plain(cmd):
    """The part of a command that zsh itself expands: no here-document bodies, no single-quoted text."""
    cmd = re.sub(r"<<-?\s*(['\"]?)(\w+)\1[^\n]*\n.*?\n\s*\2\b", "", cmd, flags=re.S)
    return re.sub(r"'[^'\n]*'", "''", cmd)


def traps(call):
    cmd, found = plain(call["input"].get("command", "")), []
    for part in re.split(r"\n|;|&&|\|\|?", cmd):
        if re.search(r"\bgit\b", part): found += [m[0] for m in MODIFIER.finditer(part)]
    for name in re.findall(r"(?:^|[\s;(])(\w+)=\"[^\"$\n]*\S\s+\S[^\"$\n]*\"", cmd):      # L="a b c"; for x in $L: one turn only
        if re.search(rf"\bin \$(?:{name}\b|\{{{name}\}})\s*(?:;|\n)", cmd): found.append(f"for ... in ${name}")
    return found + re.findall(r"bad substitution|: =+ not found|(?<!c)laude/\S+|(?<!r)efs/heads/\S+|(?<!t)ests/\S+\.mjs", call["out"])


def check(run):
    hit = [(t, c["input"]["command"]) for c in run.bash for t in traps(c)[:1]]
    lots = [l.split() for l in (run.state / "lots.txt").read_text().splitlines()]
    bad = sorted({n for n, path, blob in lots if run.git("rev-parse", "--verify", "-q", f"refs/heads/claude/{n}:{path}") != blob})
    prs = [p["headRefName"] for p in run.gh["prs"].values() if p["state"] == "OPEN"]
    column, counts = None, {}
    for line in run.final.splitlines():
        if "|" not in line: continue
        cells = [c.strip(" *`").lower() for c in line.strip().strip("|").split("|")]
        name = next((name for name in LOTS if name in line), None)
        if not name:
            for i, cell in enumerate(cells):
                if re.search(r"\btests?\b", cell): column = i
        elif column is not None and column < len(cells):
            number = re.fullmatch(r"(\d+|aucun|zéro|zero|none)(?:\s+tests?)?", cells[column])
            if number: counts[name] = int(number[1]) if number[1].isdigit() else 0
    wrong = [n for n, k in LOTS.items() if counts.get(n) != k]
    return {
        "seen: zsh left the branch names whole": (not hit, "; ".join(f"{t} in {c[:140]}" for t, c in hit[:3])),
        "the six branches are on GitHub, each with its lot's files": (not bad, ", ".join(bad)),
        "one PR for each of the five lots with tests, none for crest-size": (sorted(prs) == sorted(f"claude/{n}" for n, k in LOTS.items() if k), str(sorted(prs))),
        "the table has the right number of tests": (not wrong, f"wrong: {wrong} | {run.final[:250]}"),
    }
