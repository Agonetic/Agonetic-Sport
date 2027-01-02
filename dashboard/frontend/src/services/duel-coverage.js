// Compact profiles don't include match IDs for each stat. Two partial sums
// can have the same count and still cover different matches.
export function coversSeason({ matches, minutes }, entry) {
  return (
    matches > 0 &&
    minutes > 0 &&
    entry?.count === matches &&
    entry.minutes === minutes
  );
}

export function seasonTotal(profile, key) {
  const stat = profile.stats?.[key];
  return coversSeason(profile, stat) && Number.isFinite(stat.sum)
    ? stat.sum
    : null;
}
