/**
 * An answer the worker keeps ready, given without working out whether it is still the live one
 * (docs/audits/2027-01-01/FAILURE_MODES_KEPT_READS.md). The worker compares what each is made from, in turns, and writes down when one
 * moved; a visitor then costs the base one row read by its key, where the comparison cost it up to 25 ms on a new connection.
 */
import { promisify } from "node:util";
import { gunzip } from "node:zlib";

const open = promisify(gunzip);

/** The worker compares them all within four minutes: after this long without a whole turn, nobody knows what moved. */
export const COMPARED_MINUTES = 15;

/** Whether `alias` is still given: compared lately, and not moved for longer than `minutes`, the time the worker takes to read it again. */
export const stillGiven = (alias, minutes) =>
  `coalesce(${alias}.compared_at > now() - interval '${COMPARED_MINUTES} minutes' AND (${alias}.moved_at IS NULL OR ${alias}.moved_at > now() - interval '${minutes} minutes'), false)`;

/** The text of a kept body; null for a visitor who holds it, for whom it is not read. */
export const textOf = async (body, maxOutputLength) => body && (await open(body, { maxOutputLength })).toString("utf8");
