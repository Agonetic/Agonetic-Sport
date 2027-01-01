const PLACEHOLDER_PLAYER_RE =
  /^(?:t\.?b\.?[dca]\.?|to\s+be\s+(?:decided|confirmed|announced)|unknown(?:\s+player)?|(?:player|scorer)\s+t\.?b\.?[dca]\.?|inconnu|joueur\s+inconnu|n\/a|none|null|[-–—?.\s]+)$/i;

/** Drop provider placeholder strings (e.g. "TBD", "TBC", "Unknown") so unnamed goals never show a fake scorer. */
export function cleanLivePlayerName(value) {
  if (typeof value !== "string") return null;
  const trimmed = value.trim();
  return !trimmed || PLACEHOLDER_PLAYER_RE.test(trimmed) ? null : trimmed;
}
