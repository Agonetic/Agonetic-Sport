import assert from "node:assert/strict";
import test from "node:test";
import { findCoachPortraitBatch } from "../backend/sources/coach-portrait-source.mjs";

const accented = "José Ruiz",
  plain = "Jose Ruiz";
const coach = (name, id, file) => ({
  label: { value: name },
  person: { value: "http://www.wikidata.org/entity/" + id },
  ...(file && {
    image: {
      value:
        "http://commons.wikimedia.org/wiki/Special:FilePath/" +
        encodeURIComponent(file),
    },
  }),
});
const page = (file, id) => ({
  title: "File:" + file,
  imageinfo: [
    {
      url: "https://upload.wikimedia.org/wikipedia/commons/a/a0/" + id + ".jpg",
      descriptionurl:
        "https://commons.wikimedia.org/wiki/File:" + encodeURIComponent(file),
      extmetadata: { Artist: { value: "<b>" + id + "</b>" } },
    },
  ],
});

function search(names, wikidata, commons) {
  return findCoachPortraitBatch(names, async (url, options) => {
    assert.ok(options.signal instanceof AbortSignal);
    assert.match(options.headers["User-Agent"], /Agonetic/);
    if (new URL(url).hostname === "query.wikidata.org") {
      for (const name of names) {
        assert.ok(
          options.body.get("query").includes(JSON.stringify(name) + "@en"),
        );
        assert.ok(
          options.body.get("query").includes(JSON.stringify(name) + "@fr"),
        );
      }
      return Response.json(wikidata);
    }
    assert.equal(new URL(url).hostname, "commons.wikimedia.org");
    assert.ok(commons, "only an unambiguous portrait needs a Commons lookup");
    return Response.json(commons);
  });
}

test("a matching label cannot lend a portrait to another spelling in the same batch", async () => {
  const bindings = [coach(accented, "Q1", "Ruiz.jpg")];
  const names = [plain, accented, "JOSÉ RUIZ", "José  Ruiz"];
  const result = await search(
    names,
    { results: { bindings } },
    { query: { pages: { 1: page("Ruiz.jpg", "first") } } },
  );
  assert.equal(result.get(accented).author, "first");
  for (const name of names.filter((n) => n !== accented))
    assert.equal(result.get(name), null);
});

test("distinct exact labels and distinct Commons filenames survive either order", async () => {
  const bindings = [
    coach(plain, "Q1", "Jose_Ruiz.jpg"),
    coach(accented, "Q2", "José_Ruiz.jpg"),
  ];
  const pages = {
    1: page("José Ruiz.jpg", "second"),
    2: page("Jose Ruiz.jpg", "first"),
  };
  for (const rows of [bindings, bindings.toReversed()]) {
    const result = await search(
      [plain, accented],
      { results: { bindings: rows } },
      { query: { pages } },
    );
    assert.equal(result.get(plain)?.author, "first");
    assert.equal(result.get(accented)?.author, "second");
  }
});

test("only Commons' explicit title normalization connects different spellings", async () => {
  const bindings = [
    coach("First", "Q1", "ruiz.jpg"),
    coach("Second", "Q2", "RUiz.jpg"),
  ];
  const normalized = [{ from: "File:ruiz.jpg", to: "File:Ruiz.jpg" }];
  const pages = { 1: page("Ruiz.jpg", "first"), 2: page("RUiz.jpg", "second") };
  const result = await search(
    ["First", "Second"],
    { results: { bindings } },
    { query: { normalized, pages } },
  );
  assert.equal(result.get("First").author, "first");
  assert.equal(result.get("Second").author, "second");
});

test("confirmed misses, missing files and two people sharing the exact label stay unresolved", async () => {
  const one = coach(plain, "Q1", "missing.jpg");
  for (const bindings of [
    [],
    [coach(plain, "Q1")],
    [one, coach(plain, "Q2")],
  ]) {
    assert.equal(
      (await search([plain], { results: { bindings } })).get(plain),
      null,
    );
  }
  const pages = { "-1": { title: "File:missing.jpg", missing: "" } };
  const result = await search(
    [plain],
    { results: { bindings: [one, one] } },
    { query: { pages } },
  );
  assert.equal(result.get(plain), null);
});

test("HTTP success with a Wikidata error or incomplete response cannot certify a miss", async () => {
  const error = { code: "maxlag" };
  for (const reply of [
    { error },
    {},
    { results: {} },
    { error, results: { bindings: [] } },
    { results: { bindings: [{}] } },
  ]) {
    await assert.rejects(search([plain], reply), /portrait source/i);
  }
});

test("HTTP success with a Commons error or incomplete response cannot certify a miss", async () => {
  const error = { code: "maxlag" };
  const wikidata = { results: { bindings: [coach(plain, "Q1", "Ruiz.jpg")] } };
  const pages = { 1: page("Ruiz.jpg", "first") };
  for (const reply of [
    { error },
    { query: {} },
    { error, query: { pages } },
    { query: { pages: {} } },
    { query: { pages: { 1: { title: "File:Ruiz.jpg" } } } },
    { query: { pages: { 1: { title: "File:Ruiz.jpg", imageinfo: [] } } } },
    { query: { pages: { 1: { title: "File:Ruiz.jpg", imageinfo: [{}] } } } },
    { query: { pages: { 1: { title: "File:other.jpg", missing: "" } } } },
  ]) {
    await assert.rejects(
      search([plain], wikidata, reply),
      /portrait image source/i,
    );
  }
});
