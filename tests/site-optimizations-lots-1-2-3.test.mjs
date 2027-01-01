/**
 * Red-before-code regression tests for Site Optimizations (Lots 1, 2 & 3).
 * Failure modes documented in docs/audits/2026-12-05/site-optimizations-failure-modes.md.
 */
import test from "node:test";
import assert from "node:assert/strict";

/* ----------------------------------------------------------- Lot 1: OPT-1D */

test("OPT-1D: safe-card-image allowlists origins and blocks SSRF", async () => {
  const mod = await import("../dashboard/frontend/src/server/safe-card-image.js");

  const env = {
    NEXT_PUBLIC_API_ORIGIN: "https://cdn.example.test",
    NEXT_PUBLIC_SITE_URL: "https://site.example.test",
  };
  assert.equal(mod.isAllowedCardImageUrl("https://cdn.example.test/data/sources/v2/images/a.png", env), true);
  assert.equal(mod.isAllowedCardImageUrl("https://dngp6kh9jx2bl.cloudfront.net/data/sources/v2/images/a.png", env), true);
  assert.equal(mod.isAllowedCardImageUrl("https://site.example.test/branding/vega/icon-dark.svg", env), true);

  // Blocked URLs (SSRF / arbitrary origin / non-HTTPS / credentials / traversal)
  for (const bad of [
    "",
    null,
    "http://cdn.example.test/a.png",
    "https://169.254.169.254/latest/meta-data/",
    "https://evil.example/a.png",
    "https://user:pass@cdn.example.test/a.png",
    "https://cdn.example.test/../../etc/passwd",
    "file:///etc/passwd",
  ]) {
    assert.equal(mod.isAllowedCardImageUrl(bad, env), false, `Must reject ${JSON.stringify(bad)}`);
  }
});

/* ----------------------------------------------------------- Lot 3: OPT-3A */

test("the server seeds the level ranking only when the award race is absent", async (t) => {
  const { prepareDirectoryBootstrap } = await import("../dashboard/frontend/src/server/directory-bootstrap.js");
  let season, status, levelReads;
  t.mock.method(globalThis, "fetch", async (url) => {
    if (url.includes("/manifest")) return Response.json({ defaultSeason: season });
    if (url.includes("/award?")) return new Response(null, { status });
    if (url.includes("/breakouts?")) return Response.json({ rows: [{ percentile: 92 }] });
    levelReads++;
    return Response.json({ rows: [{ playerId: "p_222222" }] });
  });
  // The speculative read for the current season and the ordinary read for a different default.
  for (season of ["2026/2027", "2025/2026"]) {
    for (status of [503, 429, 404]) {
      levelReads = 0;
      const page = await prepareDirectoryBootstrap("classement-joueurs", undefined, Date.UTC(2026, 11, 5));
      const rows = page.resources[`power-ranking:players:${season}`];
      assert.equal(levelReads, status === 404 ? 1 : 0);
      if (status === 404) assert.equal(rows[0].rankingSource, "level");
      else assert.equal(rows, undefined);
      assert.equal(page.resources[`power-ranking:breakouts:${season}`][0].score, 92);
    }
  }
});

test("OPT-3A: directory-bootstrap & directory-route provide SSR+ISR hydration for the 6 strategic directory pages", async () => {
  const { prepareDirectoryBootstrap } = await import(
    "../dashboard/frontend/src/server/directory-bootstrap.js"
  );
  const manifest = {
    storage: "aws-relational",
    publicationVersion: "99",
    retrievedAt: "2026-12-05T12:00:00Z",
    defaultSeason: "2026/2027",
    capabilities: {
      compactReads: { home: true, player: true, club: true, players: true, clubs: true },
      boundedArchive: true,
    },
    competitions: [{ id: "l_3FJFUl", name: "Ligue 1", country: "FRA" }],
    seasons: [{ id: "2026/2027", chunks: [] }],
  };

  // Power Ranking bootstrap seeds exact useWholeRanking (/api/rankings/level, normalized) + useClubRanking keys
  const prBoot = await prepareDirectoryBootstrap(
    "power-ranking",
    async (url) => {
      if (url.startsWith("/api/dashboard/manifest")) return manifest;
      if (url.startsWith("/api/rankings/level?")) {
        return {
          total: 100,
          position: null,
          rows: [{ rank: 1, positionRank: 1, positionKey: "winger", playerId: "p_111111", name: "Test" }],
        };
      }
      if (url.startsWith("/api/rankings/power?") && url.includes("kind=clubs")) {
        return { rows: [{ rank: 1, teamId: "t_111111", name: "PSG" }] };
      }
      assert.fail(`Unexpected power-ranking bootstrap URL: ${url}`);
    },
    1700000000000,
  );
  assert.ok(prBoot?.resources?.manifest);
  assert.ok(prBoot.resources["power-ranking:all:2026/2027:men:all:1"]);
  assert.equal(prBoot.resources["power-ranking:all:2026/2027:men:all:1"].rows[0].role, "winger");
  assert.equal(prBoot.resources["power-ranking:all:2026/2027:men:all:1"].rows[0].roleRank, 1);
  assert.ok(prBoot.resources["power-ranking:clubs:2026/2027"]);

  // Ballon d'Or bootstrap seeds exact useBallonDorRanking (/api/rankings/award, falling back to /api/rankings/level) + useBreakoutResource keys
  const bdBoot = await prepareDirectoryBootstrap(
    "classement-joueurs",
    async (url) => {
      if (url.startsWith("/api/dashboard/manifest")) return manifest;
      if (url.startsWith("/api/rankings/award?")) return { rows: [{ rank: 1, playerId: "p_111111", score: 82.4 }] };
      if (url.startsWith("/api/rankings/breakouts?")) return { rows: [{ rank: 1, playerId: "p_222222", percentile: 92 }] };
      assert.fail(`Unexpected classement-joueurs bootstrap URL: ${url}`);
    },
    1700000000000,
  );
  assert.ok(bdBoot.resources["power-ranking:players:2026/2027"]);
  assert.equal(bdBoot.resources["power-ranking:players:2026/2027"][0].score, 82.4);
  assert.ok(bdBoot.resources["power-ranking:breakouts:2026/2027"]);
  assert.equal(bdBoot.resources["power-ranking:breakouts:2026/2027"][0].score, 92);

  // Ballon d'Or bootstrap falls back cleanly to /api/rankings/level when /api/rankings/award returns 404 (null)
  const bdFallback = await prepareDirectoryBootstrap(
    "classement-joueurs",
    async (url) => {
      if (url.startsWith("/api/dashboard/manifest")) return manifest;
      if (url.startsWith("/api/rankings/award?")) return null;
      if (url.startsWith("/api/rankings/level?")) return { rows: [{ rank: 1, playerId: "p_fallback", score: 77.1 }] };
      if (url.startsWith("/api/rankings/breakouts?")) return null;
      assert.fail(`Unexpected fallback URL: ${url}`);
    },
    1700000000000,
  );
  assert.equal(bdFallback.resources["power-ranking:players:2026/2027"][0].playerId, "p_fallback");

  // Archives bootstrap seeds archive:indexes:<generation>
  const archBoot = await prepareDirectoryBootstrap(
    "archives",
    async (url) => {
      if (url.startsWith("/api/dashboard/manifest")) return manifest;
      if (url.includes("kind=results")) return { seasons: [{ id: "1998/1999", matches: 380 }] };
      if (url.includes("kind=goals")) return { seasons: [{ id: "1998/1999", goals: 900 }] };
      return null;
    },
    1700000000000,
  );
  assert.ok(Array.isArray(archBoot.resources["archive:indexes:99"]));

  // Graceful fallback on API failure (never throws during offline build or outage)
  const failed = await prepareDirectoryBootstrap("nations", async () => {
    throw new Error("offline");
  });
  assert.equal(failed, null);
});
