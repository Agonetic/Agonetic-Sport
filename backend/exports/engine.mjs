import { readFileSync } from "node:fs";
import { minuteOutcome } from "./inplay.mjs";

const [, model, rows] = JSON.parse(readFileSync(0, "utf8"));
const values = rows.map(({ rates, minute, state }) =>
  minuteOutcome(...rates, minute, state, model, 0, false, true),
);
process.stdout.write(JSON.stringify(values));
