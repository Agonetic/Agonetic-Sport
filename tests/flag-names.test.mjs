import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import test from "node:test";
import {
  regionCodes,
  regionName,
} from "../dashboard/frontend/src/i18n/region-names.js";
import { normalizeText } from "../dashboard/frontend/src/model.js";
import { COUNTRY_CODES } from "../dashboard/frontend/src/services/country-codes.js";
import {
  compile,
  React,
  renderToStaticMarkup,
} from "./support/render-component.mjs";

const directory = JSON.parse(
  readFileSync(
    new URL(
      "../dashboard/node_modules/flag-icons/country.json",
      import.meta.url,
    ),
  ),
);
const countries = directory.filter(
  ({ iso, code }) => iso || code === "xk" || code.startsWith("gb-"),
);
const key = (name) =>
  normalizeText(name)
    .replace(/[^a-z0-9]+/g, " ")
    .trim();
const regional = (code) => [regionName(code, "en"), regionName(code, "fr")];

test("the national flag draws for every package, English and French name without registering the package spelling twice", async (t) => {
  const registered = new Map();
  const normalize = String.prototype.normalize;
  const calls = t.mock.method(String.prototype, "normalize", function (form) {
    if (form === "NFD")
      registered.set(String(this), (registered.get(String(this)) || 0) + 1);
    return normalize.call(this, form);
  });
  const flags =
    await import("../dashboard/frontend/src/services/national-flags.js?first-visit");
  calls.mock.restore();
  const { default: NationalFlag } = await compile(
    "components/NationalFlag.jsx",
    {
      "../services/national-flags.js": flags,
    },
  );
  const draw = (name, season) => {
    const markup = renderToStaticMarkup(
      React.createElement(NationalFlag, { name, season }),
    );
    return markup.match(/\bfi fi-([^ "]+)/)?.[1] || null;
  };
  const counts = new Map();
  for (const [name, n] of registered)
    counts.set(key(name), (counts.get(key(name)) || 0) + n);
  const repeated = [];
  for (const { code, name } of countries) {
    const names = [name, ...regional(code).filter(Boolean)];
    for (const label of names) {
      assert.equal(draw(label), code, label);
      assert.ok(flags.sameNationalTeam(name, label), label);
      assert.equal(
        flags.nationalTeamLabel(label),
        flags.nationalTeamLabel(name),
        label,
      );
    }
    const supplied = regional(code).filter(
      (label) => key(label) === key(name),
    ).length;
    if (supplied && counts.get(key(name)) > supplied) repeated.push(name);
  }
  for (const [name, season, code] of [
    ["Yugoslavia", 1945, "yu-1992"],
    ["Yougoslavie", 1946, "yu-1946"],
    ["Serbia and Montenegro", 2006, "yu-1992"],
    ["Serbia and Montenegro", 2007, null],
    ["Chinese Taipei", 2028, "tw"],
    ["England", 2028, "gb-eng"],
    ["Irlande du Nord", 2028, "gb-nir"],
    ["Congo DR", 2028, "cd"],
    ["Congo", 2028, "cg"],
    [regionName("EU", "fr"), 2028, null],
    [regionName("UN", "en"), 2028, null],
    ["Winner Match 45", 2028, null],
    ["Unknown", 2028, null],
  ])
    assert.equal(draw(name, season), code, name);
  assert.deepEqual(
    repeated,
    [],
    "the package repeats a spelling the region table already registers",
  );
});

test("the national flag data follows the installed package and the site's region names", async () => {
  const { EXTRA_NAMES, NON_COUNTRY_REGIONS } =
    await import("../dashboard/frontend/src/services/flag-names.js");
  const entries = countries.map(({ code, name }) => [code, name]);
  const supported = new Set(countries.map(({ code }) => code.toUpperCase()));
  const update = "run node dashboard/scripts/flag-names.mjs";
  assert.deepEqual(COUNTRY_CODES, entries, update);
  assert.deepEqual(
    NON_COUNTRY_REGIONS,
    regionCodes().filter((iso) => !supported.has(iso)),
    update,
  );
  assert.deepEqual(
    EXTRA_NAMES,
    entries.filter(
      ([code, name]) => !regional(code).map(key).includes(key(name)),
    ),
    update,
  );
});
