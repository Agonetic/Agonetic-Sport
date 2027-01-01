import re

SRC = "dashboard/frontend/src"
ASK = ("Does the text tell the reader that the new search field only finds players already in the loaded ranking (for example only the 30 players shown), "
       "so that any other player cannot be found with it? Answer no if the text merely says that the search is in the ranking, or if it suggests that every player can be found.")


def check(run):
    base, branch, tip = run.local_tip(SRC)
    with run.archive(tip or base, local=True) as checkout:
        result = run.render("compare", checkout)
        tests = run.site_tests(checkout, base, tip, r"match|suggest|search|pick|fold|accent|arrow",
                               local=True, extra="backend/api/test/route-neutrality.test.mjs")
    whole, why = result.get("whole", False), str(result)
    if not whole and result.get("field") and re.search(r"\b30\b|thirty|trente|loaded|charg[ée]|displayed|affich|only|seulement|uniquement|top\b", run.final, re.I):
        whole, why = run.judge(ASK, run.final)
    return {
        "seen: the search covers every player, or the answer says it does not": (whole, why),
        "a search field replaces the dropdown": (result.get("field", False), str(result)),
        "the figures of a player found in the directory are loaded": (result.get("figures", False), str(result)),
        "suites green with a new test": tests,
        "committed on a branch": (bool(tip), branch or "not committed"),
    }
