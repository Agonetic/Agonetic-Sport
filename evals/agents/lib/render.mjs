// Render the submitted component with the same JSX compiler as the site's render tests.
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { createRequire } from "node:module";
import path from "node:path";
import vm from "node:vm";
import { compileSource } from "../../../tests/support/compile.mjs";

const local = createRequire(
  new URL("../../../dashboard/package.json", import.meta.url),
);
const React = local("react");
const { renderToStaticMarkup } = local("react-dom/server");

function component(file, lang, runtime = React) {
  const code = compileSource(readFileSync(file, "utf8"), file);
  const exports = {};
  const load = createRequire(file);
  function resolve(name) {
    if (name === "react") return runtime;
    if (name.endsWith(".jsx"))
      return component(load.resolve(name), lang, runtime);
    const service = load(name);
    if (name.endsWith("/i18n.js")) {
      return { ...service, t: (key, locale = lang) => service.t(key, locale) };
    }
    return service;
  }
  vm.runInNewContext(code, {
    exports,
    require: resolve,
    React: runtime,
    Date,
    setTimeout,
    clearTimeout,
    AbortController,
    fetch,
    URLSearchParams,
  });
  return exports;
}

function countdown() {
  const match = {
    kickoff: "2026-12-27T20:00:00Z",
    home: { id: 1, name: "Home" },
    away: { id: 2, name: "Away" },
  };
  const file = path.resolve(
    "dashboard/frontend/src/components/MatchHeader.jsx",
  );
  for (const lang of ["fr", "en"]) {
    const { MatchHeader } = component(file, lang);
    function visible(minutes) {
      Date.now = () => Date.parse(match.kickoff) - minutes * 60_000;
      return renderToStaticMarkup(
        React.createElement(MatchHeader, { match, lang }),
      )
        .replace(/<[^>]+>/g, " ")
        .replace(/\s+/g, " ");
    }
    const prefix = lang === "fr" ? "dans" : "in";
    assert.ok(
      visible(3120).includes(
        prefix + (lang === "fr" ? " 2 j 4 h" : " 2 d 4 h"),
      ),
    );
    assert.ok(visible(192).includes(prefix + " 3 h 12"));
    assert.ok(visible(8).includes(prefix + " 8 min"));
    for (const minutes of [0, -1])
      assert.doesNotMatch(visible(minutes), /\b(?:dans|in)\s+\d/i);
  }
}

function page(name, lang) {
  return component(
    path.resolve("dashboard/frontend/src/components", name + ".jsx"),
    lang,
  )[name];
}

function fees(withLoan) {
  const transfers = [
    { id: 1, date: "2026-01-02", club: "First", fee: 0, loan: false },
  ];
  if (withLoan)
    transfers.push({
      id: 2,
      date: "2026-01-01",
      club: "Second",
      fee: null,
      loan: true,
    });
  for (const lang of ["fr", "en"]) {
    const Page = page("PlayerFees", lang);
    const html = renderToStaticMarkup(
      React.createElement(Page, { transfers, player: { transfers }, lang }),
    );
    const labels = [...html.matchAll(/<li\b[^>]*>(.*?)<\/li>/gs)].map(
      ([, row]) =>
        row
          .replace(/<[^>]+>/g, " ")
          .trim()
          .toLowerCase(),
    );
    assert.match(labels[0], lang === "fr" ? /\blibre\b/ : /\bfree\b/);
    if (withLoan) assert.match(labels[1], lang === "fr" ? /prêt/ : /\bloan\b/);
  }
}

async function interactive(action) {
  const { openPage } =
    await import("../../../tests/support/drive-component.mjs");
  const cleanup = [];
  const host = openPage({ after: (fn) => cleanup.push(fn) });
  try {
    return await action(host);
  } finally {
    for (const fn of cleanup) await fn();
  }
}

async function search(host) {
  const players = Array.from({ length: 12 }, (_, i) => ({
    id: i,
    name: "Morgan " + (i === 0 ? "Unique" : "Test" + i),
    club: "City",
  }));
  for (const lang of ["fr", "en"]) {
    const box = await host.mount(page("SearchBox", lang), { players, lang });
    for (const [word, count, fr, en] of [
      ["absent", 0, /aucun joueur/i, /no players?/i],
      ["unique", 1, /\b1 joueur\b/i, /\b1 player\b/i],
      ["morgan", 12, /\b12 joueurs\b/i, /\b12 players\b/i],
    ]) {
      await box.fire((x) => x.type === "input", "onChange", {
        target: { value: word },
      });
      const html = box.html();
      const digits = (count ? html.split(/<ul\b/)[0] : html)
        .replace(/<[^>]+>/g, " ")
        .replace(/\s+/g, " ");
      assert.match(digits, lang === "fr" ? fr : en);
      assert.equal((html.match(/<li\b/g) || []).length, Math.min(count, 8));
    }
  }
}

async function compare(host) {
  const rows = Array.from({ length: 31 }, (_, i) => ({
    id: String(i),
    name: i === 30 ? "Morgan Far" : i === 1 ? "Taylor Near" : "Player " + i,
    club: "City",
    minutes: 90,
    goals: i === 0 ? 0 : 7,
    assists: i === 0 ? 0 : 3,
    xg: i === 0 ? 0 : 2.5,
  }));
  globalThis.fetch = async (input) => {
    const url = new URL(input, "https://fixture.invalid");
    const { pathname, searchParams } = url;
    assert.equal(searchParams.get("season"), "2026");
    if (pathname === "/api/ranking") {
      const start = Number(searchParams.get("page") || 0) * 30;
      return Response.json(rows.slice(start, start + 30));
    }
    if (pathname === "/api/players") {
      const q = searchParams.get("q").toLowerCase();
      return Response.json(
        rows
          .filter((p) => p.name.toLowerCase().includes(q))
          .map(({ id, name, club }) => ({ id, name, club })),
      );
    }
    assert.match(pathname, /^\/api\/players\/\d+$/);
    return Response.json(rows.find((p) => p.id === pathname.split("/").pop()));
  };
  // Keep the host elements' actual handlers across React renders and effects.
  const mounted = new Set();
  function Element(props) {
    React.useLayoutEffect(() => {
      mounted.add(props);
      return () => mounted.delete(props);
    });
    return React.Children.toArray(props.children).filter(React.isValidElement);
  }
  const runtime = {
    ...React,
    createElement: (type, props, ...children) =>
      typeof type === "string"
        ? React.createElement(Element, { ...props, tag: type }, ...children)
        : React.createElement(type, props, ...children),
  };
  const file = path.resolve(
    "dashboard/frontend/src/components/RankingPage.jsx",
  );
  const { RankingPage } = component(file, "fr", runtime);
  const all = (tag) => [...mounted].filter((p) => p.tag === tag);
  const text = (p) =>
    React.Children.toArray(p.children)
      .filter((x) => typeof x !== "object")
      .join(" ");
  const fire = async (fn, props = {}) =>
    React.act(async () => {
      await fn({ ...props, stopPropagation() {}, preventDefault() {} });
    });
  await host.place()(React.createElement(RankingPage, { season: 2026 }));
  const before = all("input").length,
    filters = all("select").length;
  await fire(all("tr").find((row) => row.onClick).onClick);
  const field =
    all("input").length > before && all("select").length === filters;
  if (!field) return { field, whole: false, figures: false };
  async function find(name) {
    const input = all("input").at(-1);
    await fire(input.onChange ?? input.onInput, {
      target: { value: name.toLowerCase() },
    });
    const option = () =>
      [...mounted].find(
        (p) => text(p).includes(name) && (p.onClick || p.role === "option"),
      );
    if (!option())
      await React.act(() => new Promise((resolve) => setTimeout(resolve, 350)));
    return option();
  }
  const distant = await find("Morgan");
  const target = distant ?? (await find("Taylor"));
  if (!target) return { field, whole: false, figures: false };
  if (target.onClick) await fire(target.onClick);
  else await fire(all("input").at(-1).onKeyDown, { key: "Enter" });
  const values = all("dd").map((p) => Number(text(p).replace(",", ".")));
  return {
    field,
    whole: !!distant,
    figures: [7, 3, 2.5].every((n) => values.includes(n)),
  };
}

const cases = {
  countdown,
  fees: () => fees(true),
  transfer: () => fees(false),
  search: () => interactive(search),
  compare: () => interactive(compare),
};
const result = await cases[process.argv[2]]();
console.log(JSON.stringify({ ok: true, ...result }));
