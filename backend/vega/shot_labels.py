"""Text printed on a shot report is never used to choose a player."""
from unicodedata import category


def shot_label(value):
    """Keep normal name punctuation and accents, excluding placeholders and markup."""
    if not isinstance(value, str) or not value.isprintable():
        return None
    name = value.strip()
    if (not name or len(name) > 120 or name.casefold() in
            {"na", "n/a", "nan", "null", "none", "unknown", "unknown player", "unidentified", "tbc", "tbd"}):
        return None
    if not any(ch.isalpha() for ch in name) or not all(
        ch.isalpha() or ch in " .,'’ʻʼ-‐‑·" or category(ch) in ("Mn", "Mc") for ch in name
    ):
        return None
    return name
