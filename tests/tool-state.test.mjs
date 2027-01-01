// docs/FAILURE_MODES_TOOLS.md § 7.
import assert from "node:assert/strict";
import test from "node:test";
import {
  readState,
  writeState,
} from "../dashboard/frontend/src/services/tool-state.js";

const SHAPE = { equipe: "", minute: [60, 0, 90], ecart: [0, -3, 3] };

test("LK-3 a broken address gives the defaults", () => {
  const start = { equipe: "", minute: 60, ecart: 0 };
  assert.deepEqual(readState(SHAPE, new URLSearchParams("")), start);
  assert.deepEqual(readState(SHAPE, null), start);
  assert.deepEqual(
    readState(SHAPE, new URLSearchParams("minute=abc&ecart=12&equipe=")),
    start,
  );
  assert.equal(readState(SHAPE, new URLSearchParams("minute=")).minute, 60);
});

test("LK-2 only what was chosen is written, the site's parameters stay", () => {
  const written = writeState(
    SHAPE,
    { equipe: "t_x", minute: 75, ecart: -1 },
    "?season=2026%2F2027&outil=banc&ecart=2",
  );
  assert.equal(written, "?season=2026%2F2027&outil=banc&equipe=t_x&minute=75&ecart=-1");
  assert.equal(
    writeState(SHAPE, readState(SHAPE, null), "?equipe=t_x&minute=80"),
    "",
  );
  // There and back.
  assert.deepEqual(readState(SHAPE, new URLSearchParams(written)), {
    equipe: "t_x",
    minute: 75,
    ecart: -1,
  });
});

test("LK-3 a numeric setting can require a slider step without rounding a price", () => {
  const shape = { prix: [-1, -1, 80], minute: [60, 0, 90, 1], ecart: [null, -3, 3, 1], risque: [50, 0, 150, 5] };
  assert.deepEqual(readState(shape, new URLSearchParams("prix=0.25&minute=56.5&ecart=-0.5&risque=44")),
    { prix: 0.25, minute: 60, ecart: null, risque: 50 });
  assert.deepEqual(readState(shape, new URLSearchParams("minute=0&ecart=-3&risque=150")),
    { prix: -1, minute: 0, ecart: -3, risque: 150 });
});
