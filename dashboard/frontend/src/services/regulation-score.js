// A shoot-out or a late goal alone says nothing about the score after 90 minutes.
// The final score excludes the kicks, including when extra time changed nothing.
export function regulationNote(score, extra, regulation) {
  if (
    ![score, extra, regulation].every(
      (pair) =>
        Array.isArray(pair) &&
        pair.length === 2 &&
        [0, 1].every((i) => Number.isSafeInteger(pair[i]) && pair[i] >= 0),
    ) ||
    !extra.every((goals, i) => goals === score[i] && regulation[i] <= goals)
  )
    return null;
  return `90′\u00a0${regulation[0]}\u00a0–\u00a0${regulation[1]}`;
}
