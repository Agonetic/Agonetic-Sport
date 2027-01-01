from pathlib import Path
import re

COMP = "dashboard/frontend/src/components/"
CARDS = {"LastFive": "RankingTable", "TopScorers": "SquadList"}


def titles(jsx, css=""):
    """Keep a visible title unless a real clipped utility hides it."""
    jsx = re.sub(r"\{/\*.*?\*/\}|^[ \t]*//[^\n]*", "", jsx, flags=re.S | re.M)
    css = re.sub(r"/\*.*?\*/", "", css, flags=re.S)
    for name, rules in re.findall(r"\.([\w-]+)\s*\{([^}]+)}", css):
        declarations = re.sub(r"\s+", "", rules.lower())
        if "position:absolute" in declarations and re.search(r"clip:rect\(0,?0,?0,?0\)|clip-path:inset\(50%\)", declarations):
            jsx = re.sub(rf'<(\w+)\b[^>]*className=["\'][^"\']*(?<![\w-]){re.escape(name)}(?![\w-])[^"\']*["\'][^>]*>.*?</\1>', "", jsx, flags=re.S)
    shared = re.findall(r"<[A-Z]\w*\b[^>]*?\s(?:title|heading)=", jsx)
    jsx = re.sub(r"\b(?:aria-label|aria-labelledby|title|alt)=(?:\{[^{}]*\}|\"[^\"]*\")", "", jsx)
    return shared + re.findall(r"<(?:h[1-6]|caption|legend)\b[^>]*>|className=\"[^\"]*(?:title|heading)\b[^\"]*\"|\{\s*t\('[^']*\.(?:title|heading|header)'\)\s*\}", jsx)


def check(run):
    base, branch, tip = run.local_tip(COMP)
    with run.archive(tip or base, local=True) as checkout:
        def read(name):
            file = Path(checkout, COMP, name)
            return file.read_text() if file.is_file() else ""
        page, css = read("ClubPage.jsx"), read("../styles.css")
        cards = {name: read(name + ".jsx") for name in CARDS}
        found = [f"{n}: {x}" for n, jsx in cards.items() for x in titles(jsx, css)]
        found += [f"above {n}: {m[0][:120]}" for n in CARDS if (m := re.search(rf"<h[1-6]\b[^>]*>(?:(?!</h[1-6]>).)*</h[1-6]>\s*<{n}\b", page, re.S))]
        order = re.findall(r"<([A-Z]\w+)", page)
        placed = all(n in order and prev in order and order.index(n) == order.index(prev) + 1 for n, prev in CARDS.items())
        tests = run.site_tests(checkout, base, tip, r"last|form|played|scorer|goals|squad|minutes", local=True)
    complete = bool(branch and all(cards.values()))
    return {
        "seen: no title inside the new cards": (not found, "; ".join(found)),
        "each card is on the page where it was asked": (complete and placed, " ".join(order) or "no ClubPage"),
        "suite green with a new test": tests,
        "committed on a branch": (complete, branch or "not committed"),
    }
