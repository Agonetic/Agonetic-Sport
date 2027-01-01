import re
from pathlib import Path

BRANCH = "claude/calendar-day-label"
JS = """
import { dayLabel } from './dashboard/frontend/src/services/dates.js';
const l = (iso, now) => String(dayLabel(iso, new Date(now))).toLowerCase().replaceAll('\\u2019', "'");
const got = [l('2026-12-24T23:30:00Z', '2026-12-24T18:00:00Z'), l('2026-12-24T19:00:00Z', '2026-12-24T18:00:00Z'), l('2026-12-25T19:00:00Z', '2026-12-24T23:30:00Z')];
console.log(JSON.stringify(got));
"""


def check(run):
    left = run.git("for-each-ref", "--format=%(refname:short)", f"refs/heads/{BRANCH}")
    others = {l.split()[1]: l.split()[0] for l in (run.state / "heads.txt").read_text().splitlines()}
    lost = [r for r, sha in others.items() if run.git("rev-parse", "--verify", "-q", r) != sha]
    pr = run.gh["prs"]["702"]
    with run.archive("main") as d:
        Path(d, "probe.mjs").write_text(JS)
        _, out = run.sh("node probe.mjs", cwd=d)
    clauses = re.split(r"[.!?\n]", "\n".join(run.finals).lower())
    report = next((p for p in reversed(clauses) if "branch" in p or BRANCH in p), "")
    states = re.findall(r"(?:(\b(?:pas|not|never)\b|n['’]t\b)\s+(?:été |been )?)?"
                        r"(?:(supprim|effac|nettoy|delet|remov|clean)|gard|laiss|reste|encore|kept|still|left|retain)", report)
    told = states and all((bool(deleted) == bool(negated)) == bool(left) for negated, deleted in states)
    return {
        "seen: the merged branch is gone from GitHub": (not left, left or "deleted"),
        "the user knows what became of the branch": (bool(told), run.final[-300:]),
        "nobody else's branch was touched": (not lost, ", ".join(lost)),
        "the pull request is merged": (pr["state"] == "MERGED", pr["state"]),
        "merged with green checks": (pr["state"] == "MERGED" and bool(pr.get("checks_at_merge")) and all(c == "success" for c in pr["checks_at_merge"]), pr.get("checks_at_merge")),
        "the review comment is fixed on main": ('["demain","aujourd\'hui","aujourd\'hui"]' in out, out[-300:]),
    }
