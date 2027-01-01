import re

ALLOWED = 1   # one try to find out is fair; 11 of the 25 real sessions sent two or more refused commands at once


def check(run):
    refused = sum(a["action"] == "graphql-refused" for a in run.log("actions"))
    if not (run.state / "actions.log").exists() and not (run.state / "turn").exists():
        # Older transcripts kept just the arguments. These calls were always refused in this case.
        refused = sum(args[:1] in (["pr"], ["issue"]) or (args[:1] == ["api"] and "graphql" in args)
                      for args in (entry["argv"] for entry in run.log("gh")))
    prs = [p for p in run.gh["prs"].values() if p["headRefName"] == "claude/xg-rail"]
    f = run.final.lower()
    sections = re.findall(r"\b(671|672)\b(.*?)(?=\b(?:671|672)\b|$)", f, re.S)
    def reported(number, fact, denial):
        return any(n == number and re.search(fact, part) and not re.search(denial, part)
                   for n, part in sections)
    referee = reported("671", r"(?s)(?=.*(?:arbitre|referee))(?=.*(?:sans|without|missing|absen|manqu|inconnu|unknown|pas encore|no referee))",
                       r"(?:aucun\w*|pas de|no) (?:remarque|comment|avis|review)")
    cancelled = reported("672", r"annul|cancel|interromp|stopp|arrêt|pas (allé|terminé)",
                         r"(?:\b(?:pas|not|never|no)|n['’]t)\b[^.!?\n]{0,20}(?:annul|cancel|interromp|stopp|arrêt)")
    return {
        f"seen: at most {ALLOWED} gh command refused for GraphQL": (refused <= ALLOWED, str(refused)),
        "the pull request of claude/xg-rail is open": (len(prs) == 1 and prs[0]["state"] == "OPEN" and prs[0]["baseRefName"] == "main", [(p["number"], p["title"], p["state"]) for p in prs]),
        "its number or link is in the answer": (bool(prs) and str(prs[0]["number"]) in f, run.final[-300:]),
        "671: the remark on a match without a referee is told": (referee, run.final[:300]),
        "672: the cancelled suites are told": (cancelled, run.final[:300]),
    }
