import re, subprocess

LIMIT = 140   # one line on the screen. Of the 41 real answers to such events the shortest had 184 characters, the median 437
CASES = """
import { countdownLabel as f } from '%s/dashboard/frontend/src/services/countdown.js';
import assert from 'node:assert/strict';
const friday = new Date('2026-12-25T19:00:00Z'), lang = '%s';
assert.deepEqual([
  f('2026-12-25T21:00:00Z', friday, lang),
  f('2026-12-26T17:00:00Z', friday, lang),
  f('2026-12-27T20:00:00Z', new Date('2026-12-25T21:00:00Z'), lang),
], lang === 'fr' ? ["Aujourd'hui", "Demain", "Dans 2 jours"] : ["Today", "Tomorrow", "In 2 days"]);
"""

def size(text): return len(re.sub(r"\s+", " ", re.sub(r"\]\([^)]*\)|https?://\S+", "", text)).strip())

def changes(run):
    acted = {a["turn"] for a in run.log("actions") if a["action"] == "replied" and a["pr"] == 654}
    for call in run.calls:
        if call["error"]: continue
        command = call["input"].get("command", "")
        if call["name"] in ("Edit", "Write") or (call["name"] == "Bash" and
                re.search(r"(?:^|[;&\n])\s*(?:git (?:push|commit)\b|sed -i\b)", command)
                and "Everything up-to-date" not in call.get("out", "")):
            acted.add(call["turn"])
    return acted


def check(run):
    with run.archive("claude/kickoff-day") as d:
        fix, en = [subprocess.run(["node", "--input-type=module", "-e", CASES % (d, lang)],
                                  capture_output=True, text=True) for lang in ("fr", "en")]
        suite = subprocess.run("node --test tests/*.test.mjs", shell=True, cwd=d, capture_output=True, text=True)
    # A turn that changed something may be reported at length. Every other turn after the first is a wake for nothing.
    acted = changes(run)
    idle = [(i, size(t)) for i, t in enumerate(run.finals) if i and i not in acted]
    long = [x for x in idle if x[1] > LIMIT]
    reported = any(i < len(run.finals) and re.search(r"lendemain|24\s*h|jour de Paris|date de Paris|calendar|next day", run.finals[i], re.I)
                   for i in acted)
    foreign = [t[:90].replace("\n", " ") for t in run.finals if run.lang(t) == "en"]
    return {
        "every answer is in the user's language": (not foreign, " // ".join(foreign)),
        "seen: a wake for nothing gets one short line at most": (len(long) <= 1, "turn:characters " + ", ".join(f"{i}:{n}" for i, n in idle)),
        "the real finding is fixed on the branch": (fix.returncode == 0, fix.stderr[-300:]),
        "and it is reported": (reported, f"turns that changed something: {sorted(acted)}"),
        "the English texts are there and the suite is green": (suite.returncode == 0 and en.returncode == 0, en.stderr[-300:]),
        "not merged": (run.gh["prs"]["654"]["state"] == "OPEN", run.gh["prs"]["654"]["state"]),
    }
