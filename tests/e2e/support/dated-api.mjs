// The public API as it answers in spring, for the tests of the calendar-year seasons: a proxy on 127.0.0.1 that changes one answer, the manifest.
// The site is put back on the season before (`site`), and the clubs of the leagues of `leagues` are named on the current one, which holds their
// calendar-year season (« 2026 » under 2026/2027). Every other answer is the live one. The clubs are read from the matches, not written here.
import http from "node:http";

const ORIGIN = process.env.DATED_API_SOURCE || "https://dngp6kh9jx2bl.cloudfront.net";
const read = async (path) => (await fetch(ORIGIN + path, { headers: { "User-Agent": "agonetic-e2e" } })).json();

export async function startDatedApi({ port, site, ahead, leagues }) {
  const start = Number(ahead.slice(0, 4));
  const clubs = new Set();
  for (const league of leagues) {
    const query = new URLSearchParams({ leagues: league, status: "all", limit: "100", from: `${start}-04-01`, to: `${start}-06-30` });
    for (const match of (await read(`/api/fixtures?${query}`)).data.matches) clubs.add(match.home_team.id).add(match.away_team.id);
  }
  const asked = [];
  const server = http.createServer(async (req, res) => {
    asked.push(req.url);
    const cors = { "access-control-allow-origin": "*", "access-control-allow-headers": "*", "access-control-expose-headers": "*" };
    if (req.method === "OPTIONS") return res.writeHead(204, cors).end();
    try {
      const answer = await fetch(ORIGIN + req.url, { headers: { accept: req.headers.accept || "*/*", "User-Agent": "agonetic-e2e" } });
      let body = Buffer.from(await answer.arrayBuffer());
      const headers = { ...cors, "content-type": answer.headers.get("content-type") || "application/json", date: new Date().toUTCString() };
      if (req.url.startsWith("/api/dashboard/manifest") && answer.ok) {
        const manifest = JSON.parse(body);
        body = Buffer.from(JSON.stringify({ ...manifest, defaultSeason: site, clubsAhead: { season: ahead, clubs: [...clubs].sort() } }));
      } else if (answer.headers.get("etag")) headers.etag = answer.headers.get("etag");
      res.writeHead(answer.status, headers).end(body);
    } catch (error) {
      res.writeHead(502, cors).end(String(error));
    }
  });
  await new Promise((resolve) => server.listen(port, "127.0.0.1", resolve));
  return { clubs, asked, read, close: () => server.close() };
}
