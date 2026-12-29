// The site with a made-up person signed in, to look at /connexion and /compte without any account server:
//   node tests/e2e/support/account-preview.mjs [site origin] [port] [new]
// `new`: nobody is signed in; an account created there is empty, and is welcomed (docs/COMPTES_SITE.md, section 11).
// `past_due`: a renewal awaiting confirmation. `unpaid`: the same after the retries, without a renewal date.
// Everything goes to the site as it is, except its calls about an account, answered here in memory.
import http from "node:http";
import { readFileSync } from "node:fs";
import { toContract } from "../../../dashboard/frontend/src/services/user-preferences.js";
import { accountStandIn } from "./account-stand-in.mjs";

const [site = "http://127.0.0.1:3306", port = "3307", start = ""] =
  process.argv.slice(2);
const seed = JSON.parse(
  readFileSync(
    new URL("../accounts/capture-seed.json", import.meta.url),
    "utf8",
  ),
);
const { state, answer } = accountStandIn({ any: true });
const outstanding = start === "past_due" || start === "unpaid";
const level = start === "past_due" ? 3 : 1;
state.session = start !== "new";
state.name = "Léa Martin";
state.contract = toContract({
  preferences: seed["orion.preferences.v1"],
  research: seed["statarena.research.v1"],
});
state.revision = 1;

const target = new URL(site);
const read = async (request) => {
  const parts = [];
  for await (const part of request) parts.push(part);
  return Buffer.concat(parts);
};
http
  .createServer(async (request, response) => {
    const { pathname } = new URL(request.url, site);
    const body = await read(request);
    let json = null;
    try {
      json = JSON.parse(body);
    } catch {}
    if (pathname === "/api/auth/sign-up/email")
      Object.assign(state, {
        onboarded: false,
        contract: null,
        revision: 0,
        name: json?.name ?? "",
      });
    const own = answer(request.method, pathname, json);
    if (own) {
      if (outstanding && pathname === "/api/account/session")
        own[1].level = level;
      if (outstanding && pathname === "/api/account/billing") {
        own[0] = 200;
        own[1] = {
          level,
          hasStripeCustomer: true,
          portalAvailable: true,
          hasActiveSubscription: level === 3,
          subscription: {
            subscriptionId: "sub_preview",
            status: start,
            level: 3,
            amount: 1999,
            interval: "month",
            currentPeriodEnd:
              level === 3
                ? new Date(Date.now() + 86400000).toISOString()
                : null,
            cancelAtPeriodEnd: false,
          },
        };
      }
      response.writeHead(own[0], {
        "content-type": "application/json",
        "cache-control": "no-store",
      });
      return response.end(JSON.stringify(own[1]));
    }
    const forward = http.request(
      {
        host: target.hostname,
        port: target.port,
        path: request.url,
        method: request.method,
        headers: { ...request.headers, host: target.host },
      },
      (reply) => {
        response.writeHead(reply.statusCode, reply.headers);
        reply.pipe(response);
      },
    );
    forward.on("error", () => {
      response.writeHead(502);
      response.end();
    });
    forward.end(body);
  })
  .listen(Number(port), "127.0.0.1", () =>
    console.log(`http://127.0.0.1:${port}/compte`),
  );
