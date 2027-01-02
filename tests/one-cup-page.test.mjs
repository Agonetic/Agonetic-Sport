// One page per cup (2 January 2027). The Coupe de France was there three times, and the copy that came up with the draw
// gave PSG 14 % at Concarneau: its club was a « PSG » the base did not know. The FA Cup was there twice.
import test from "node:test";
import assert from "node:assert/strict";
import {
  competitionEditions,
  editionHolder,
  findCompetition,
  listedCompetitions,
  mergeCupCatalog,
} from "../dashboard/frontend/src/services/cup-catalog.js";
import { globalCompetitionCatalog } from "../dashboard/frontend/src/services/global-search.js";
import { hasNoTable } from "../dashboard/shared/competition-scope.js";

const FRANCE = {
  id: "l_v0000180",
  name: "Coupe de France",
  country: null,
  seasons: ["2026-2027", "2025-2026", "2024-2025"],
};
const ENGLAND = {
  id: "l_v0000292",
  name: "FA Cup",
  country: "ENG",
  seasons: ["2026-2027", "2025-2026", "2024-2025"],
};
const copy = (
  folder,
  name,
  competition_id,
  season = "2026/2027",
  editions,
) => ({
  folder,
  name,
  competition_id,
  season,
  country_code: folder.slice(0, 3),
  tables: { results: { rows: 166 }, fixtures: { rows: 16 } },
  ...(editions && { editions }),
});
const index = {
  competitions: [
    copy("FRA_CUP_coupe-de-france", "Coupe de France", "l_v0000349"),
    copy("ENG_CUP_fa-cup", "FA Cup", "l_v0000088"),
  ],
};
const catalog = mergeCupCatalog([FRANCE, ENGLAND], index);
const opened = (id, edition = "") =>
  editionHolder(findCompetition(catalog, id), edition, catalog, "2027-01-02")
    ?.id;

test("a cup is listed and found once", () => {
  for (const name of ["Coupe de France", "FA Cup"]) {
    assert.equal(
      listedCompetitions(catalog).filter((c) => c.name === name).length,
      1,
      name,
    );
    assert.equal(
      globalCompetitionCatalog([FRANCE, ENGLAND], index).filter(
        (c) => c.name === name,
      ).length,
      1,
      name,
    );
  }
});

test("the Coupe de France is filed under France", () => {
  assert.equal(findCompetition(catalog, "l_v0000180").country, "FRA");
  assert.equal(findCompetition(catalog, "l_v0000292").country, "ENG");
});

test("every former address of the cup opens the one that knows its clubs", () => {
  for (const id of [
    "l_v0000180",
    "l_v0000349",
    "open-matchday:FRA_CUP_coupe-de-france",
    "open-cup:france-cup",
  ])
    assert.equal(opened(id), "l_v0000180", id);
  for (const id of ["l_v0000292", "l_v0000088", "open-matchday:ENG_CUP_fa-cup"])
    assert.equal(opened(id), "l_v0000292", id);
});

test("the season the archive holds to its final stays the archive's", () => {
  const seasons = (from) =>
    competitionEditions(from, catalog).map((e) => `${e.season} ${e.id}`);
  const france = [
    "2026-2027 l_v0000180",
    "2025-2026 l_v0000180",
    "2024/2025 open-cup:france-cup",
  ];
  assert.deepEqual(seasons(FRANCE), france);
  assert.deepEqual(
    seasons(findCompetition(catalog, "open-cup:france-cup")),
    france,
  );
  assert.deepEqual(seasons(ENGLAND), [
    "2026-2027 l_v0000292",
    "2025-2026 l_v0000292",
    "2024/2025 open-matchday:ENG_CUP_fa-cup",
  ]);
  for (const season of ["2024/2025", "2024-2025"]) {
    assert.equal(opened("l_v0000180", season), "open-cup:france-cup");
    assert.equal(opened("l_v0000349", season), "open-cup:france-cup");
  }
  assert.equal(opened("open-cup:france-cup", "2026/2027"), "l_v0000180");
});

test("a season only the copy holds keeps the copy", () => {
  const next = mergeCupCatalog([FRANCE], {
    competitions: [
      copy(
        "FRA_CUP_coupe-de-france",
        "Coupe de France",
        "l_v0000349",
        "2027/2028",
      ),
    ],
  });
  assert.ok(next.some((c) => c.folder === "FRA_CUP_coupe-de-france"));
  const alone = mergeCupCatalog([], index);
  assert.equal(
    findCompetition(alone, "l_v0000349").folder,
    "FRA_CUP_coupe-de-france",
  );
});

test("a knock-out cup has no table, a league and the European cups have theirs", () => {
  for (const name of [
    "Coupe de France",
    "FA Cup",
    "Copa del Rey",
    "Cupa Romaniei",
    "Magyar Kupa",
    "DBU Pokalen",
    "Trophee Champions",
    "Taça de Portugal",
  ])
    assert.equal(hasNoTable({ id: "l_v0000999", name }), true, name);
  for (const name of [
    "Ligue 1",
    "Super League",
    "Superligaen",
    "Kosovo Superliga",
    "Champions League",
  ])
    assert.equal(hasNoTable({ id: "l_v0000999", name }), false, name);
  assert.equal(hasNoTable({ id: "l_1XLtP0", name: "World Cup" }), false);
  assert.equal(hasNoTable(null), false);
});
