/**
 * What an answer hands over, for the store to count (MCP_RECORDS, dashboard/shared/assistant-plans.js): every player, club and match it
 * names, in the text and in the chart, as places in a day's notes. A record keeps its place for an account, so reading it again
 * counts nothing; another account's place is another, and a place says nothing of who stands in it.
 * Failure modes: FAILURE_MODES.md, M37 to M40.
 */
import { createHash } from "node:crypto";
import { RECORD_MARKS } from "../../../../dashboard/shared/assistant-plans.js";

/** The identifiers of the read API, alone or in a page's address. */
const RECORD = /\b[ptm]_[A-Za-z0-9]{6,8}\b/g;

/** A player of another season is another record: six seasons copied are six times the data. */
export function marksOf(accountId, value, chart) {
  const ids = new Set(JSON.stringify([value, chart]).match(RECORD));
  const place = (id) => createHash("sha256").update(`${accountId} ${id} ${value.saison ?? ""}`).digest().readUInt32BE() % RECORD_MARKS;
  return [...new Set([...ids].map(place))];
}
