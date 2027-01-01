// Parse the published OpenFootball 2024/25 Coupe de France text without
// interpreting a penalty shootout as the match score.
import { DATE, monthOf } from "./openfootball-cups.js";

const MATCH =
  /^\s*(?:(\d{1,2}:\d{2})\s+)?(.+?)\s+v\s+(.+?)\s{2,}(\d+)\s*[-–]\s*(\d+)(?:\s+(pen\.))?\s*(?:\(([^)]*)\))?/i;
const PAIR = /(\d+)\s*[-–]\s*(\d+)/g;

export function parseFranceCup(text) {
  if (typeof text !== "string") throw new Error("Invalid source");
  let currentDate = "",
    round = "";
  const matches = [];
  for (const line of text.split(/\r?\n/)) {
    const roundLine = line.match(/^\s*▪\s*(.+?)\s*$/);
    if (roundLine) {
      round = roundLine[1];
      continue;
    }
    const day = line.match(DATE);
    if (day) {
      const month = monthOf(day[1]);
      const expectedYear = month >= 7 ? 2024 : 2025;
      const year = day[3] ? Number(day[3]) : expectedYear;
      if (year !== expectedYear) throw new Error("Unexpected season date");
      currentDate =
        year +
        "-" +
        String(month).padStart(2, "0") +
        "-" +
        day[2].padStart(2, "0");
      continue;
    }
    if (!/\s+v\s+/.test(line)) continue;
    const row = line.match(MATCH);
    if (!row || !currentDate) throw new Error("Unrecognized match line");
    const sourceScore = [Number(row[4]), Number(row[5])];
    const otherScores = [...String(row[7] || "").matchAll(PAIR)].map(
      (value) => [Number(value[1]), Number(value[2])],
    );
    const score = row[6]
      ? { ft: otherScores[0], p: sourceScore }
      : { ft: sourceScore };
    if (!score.ft) throw new Error("Missing match score before penalties");
    const awarded = /\s+\[awarded\]\s*$/.test(line);
    matches.push({
      round,
      date: currentDate,
      team1: row[2].trim(),
      team2: row[3].trim(),
      score,
      ...(awarded && { status: "awarded" }),
    });
  }
  const declared = text.match(/#\s*Matches\s+(\d+)/i);
  if (!declared || matches.length !== Number(declared[1]))
    throw new Error("Incomplete source parsing");
  return matches;
}
