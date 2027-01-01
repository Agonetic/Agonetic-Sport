// A report's page and its six images read the API once (docs/audits/2026-12-27/FAILURE_MODES_REPORT.md).
import test, { after, before } from "node:test";
import assert from "node:assert/strict";
import { createServer } from "node:http";
import { once } from "node:events";
import { loadReport, sharedReport } from "../dashboard/frontend/src/server/report-data.js";
import { GET as reportRoute } from "../dashboard/frontend/app/api/rapport/route.js";
import { compileImageRoute } from "./support/report-image-route.mjs";

const CLUB = (n) => `t_shar0${n}`;
const SITE = "https://site.test";
let server, reads = [], down = false, failing = "", saved;
before(async () => {
  server = createServer(async (req, res) => {
    const url = new URL(req.url, "http://api.test");
    reads.push(url);
    const broken = down || url.pathname === failing;
    await new Promise((resolve) => setTimeout(resolve, 15));
    const id = url.pathname.split("/").at(-1);
    const body = broken ? null : url.pathname.startsWith("/api/teams/") ? { data: { id } }
      : url.pathname === "/api/read/club" ? { data: { teams: [{ id: url.searchParams.get("team"), name: "Club" }], matches: [], appearances: [], fixtures: [], competitions: [] } }
      : { rows: [] };
    res.writeHead(broken ? 503 : 200, { "content-type": "application/json" });
    res.end(JSON.stringify(body));
  });
  server.listen(0, "127.0.0.1");
  await once(server, "listening");
  saved = process.env.ORION_API_ORIGIN;
  process.env.ORION_API_ORIGIN = `http://127.0.0.1:${server.address().port}`;
});
after(async () => {
  if (saved === undefined) delete process.env.ORION_API_ORIGIN;
  else process.env.ORION_API_ORIGIN = saved;
  server.closeAllConnections();
  await new Promise((resolve) => server.close(resolve));
});
const image = await compileImageRoute();
const askImage = (id, n) => image.GET(new Request(`${SITE}/api/rapport/image?id=${id}&n=${n}&lang=fr`));
const clubReads = () => reads.filter((url) => url.pathname === "/api/read/club");

test("RS1 the page's report and its six images read the club once, in its light form", async () => {
  reads = [];
  assert.equal((await reportRoute(new Request(`${SITE}/api/rapport?id=${CLUB(1)}`))).status, 200);
  const images = await Promise.all([1, 2, 3, 4, 5, 6].map((n) => askImage(CLUB(1), n)));
  assert.deepEqual(images.map((r) => r.status), Array(6).fill(200));
  assert.equal(clubReads().length, 1);
  assert.equal(clubReads()[0].searchParams.get("detail"), "preview");
  assert.equal(reads.length, 3, "the club, its season, the ranking");
});

test("RS1 six images alone, asked at once, read it once too; another club is read apart", async () => {
  reads = [];
  await Promise.all([1, 2, 3, 4, 5, 6].map((n) => askImage(CLUB(2), n)));
  assert.equal(clubReads().length, 1);
  await askImage(CLUB(3), 1);
  assert.equal(clubReads().length, 2);
});

test("RS2 a report is kept a minute, by club and season, and thirty at most", async () => {
  const loads = [];
  let clock = 0;
  const load = async (id, { season }) => (loads.push(`${id} ${season}`), { id, season, load: loads.length });
  const ask = (id, season = null) => sharedReport(id, { season, now: () => clock, load });
  const first = await ask("t_a");
  clock = 59_999;
  assert.equal(await ask("t_a"), first);
  clock = 60_000;
  assert.notEqual(await ask("t_a"), first);
  assert.equal((await ask("t_a", "2025/2026")).season, "2025/2026");
  for (let i = 0; i < 30; i++) await ask(`t_many${i}`);
  const before = loads.length;
  await ask("t_many0");
  assert.equal(loads.length, before, "the thirtieth is still there");
  await ask("t_a");
  assert.equal(loads.length, before + 1, "the oldest left");
});

test("RS3 an outage or an unknown club is not kept: the next ask reads again", async () => {
  down = true;
  assert.equal((await askImage(CLUB(4), 1)).status, 502);
  down = false;
  assert.equal((await askImage(CLUB(4), 1)).status, 200);
  let answer = null;
  const load = async () => answer;
  assert.equal(await sharedReport("t_new", { load }), null);
  answer = { id: "t_new" };
  assert.equal(await sharedReport("t_new", { load }), answer);
});

test("RS3 whoever waited for a read that fails makes their own, except after the API's time-out", async () => {
  for (const [name, own] of [["Error", 6], ["TimeoutError", 1]]) {
    let calls = 0;
    const load = async () => {
      calls++;
      await new Promise((resolve) => setTimeout(resolve, 5));
      if (calls === 1) throw Object.assign(new Error("API 503"), { name });
      return { calls };
    };
    const all = await Promise.allSettled([1, 2, 3, 4, 5, 6].map(() => sharedReport(`t_${name}`, { load })));
    assert.equal(calls, own, name);
    assert.equal(all.filter((r) => r.status === "fulfilled").length, own - 1, name);
  }
});

test("RS4 the shared report is the one the loader makes", async (t) => {
  t.mock.timers.enable({ apis: ["Date"], now: Date.UTC(2027, 6, 1, 10) });
  const today = new Date();
  const timeless = ({ generatedAt, ...report }) => report;
  assert.deepEqual(timeless(await sharedReport(CLUB(5))), timeless(await loadReport(CLUB(5), { today })));
});

test("RS5 a report without one of its parts is not kept: the next image reads it whole", async () => {
  failing = "/api/rankings/power";
  reads = [];
  try {
    assert.equal((await reportRoute(new Request(`${SITE}/api/rapport?id=${CLUB(6)}`))).status, 200, "a report without its ranking, as before");
  } finally {
    failing = "";
  }
  assert.equal((await askImage(CLUB(6), 1)).status, 200);
  assert.equal(clubReads().length, 2, "read again");
  await askImage(CLUB(6), 2);
  assert.equal(clubReads().length, 2, "then kept");
});

test("RS6 the page always reads its report, and its images then follow it", async () => {
  const loads = [], load = async () => ({ load: loads.push(1) });
  await sharedReport("t_again", { fresh: true, load });
  assert.deepEqual(await sharedReport("t_again", { load }), { load: 1 });
  assert.deepEqual(await sharedReport("t_again", { fresh: true, load }), { load: 2 });
  assert.deepEqual(await sharedReport("t_again", { load }), { load: 2 });
});
