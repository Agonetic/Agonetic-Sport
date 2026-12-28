import { visitPlayerSheets } from "./player-match-sheets.js";
import { summarizeDiscipline } from "../../../shared/player-discipline.js";

export { summarizeDiscipline };

/** Per-match cards are present only when the event sheet is available. */
export async function loadDisciplineByMatch(
  client,
  matches,
  id,
  { signal } = {},
) {
  const result = new Map();
  const unique = new Map(matches.map((match) => [match?.id, { match }]));
  await visitPlayerSheets(
    client,
    [...unique.values()],
    "events",
    { signal, result },
    ({ match }, data) => {
      if (!Array.isArray(data?.events)) return;
      const { yellow, secondYellow, directRed } = summarizeDiscipline(id, [
        data,
      ]);
      result.set(match.id, { yellow, secondYellow, directRed });
    },
  );
  return result;
}
