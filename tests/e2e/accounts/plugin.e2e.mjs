// E2E — an AI application adds Agonetic Sport and reads with the person's account (docs/COMPTES_SITE.md section 18): the
// address given, the sign-in, the agreement, the token, the tools. What Claude, ChatGPT, Gemini and Antigravity do with
// the server's address alone is done here by the protocol's own client (@modelcontextprotocol/client), which finds the
// OAuth server by itself, registers, and opens the browser.
//
// Real: the site and its two pages, its /mcp relay, the MCP server (backend/assistant), the account store on a local
// PostgreSQL, the shipped access rules, and Better Auth's OAuth server, the one Neon Auth runs (auth-stand-in.mjs).
// Played: the read API's figures (backend/assistant/test/fixtures/api.mjs), behind the real gate.
// Not covered: a client known by its metadata document (CIMD), which Better Auth's plugin alone does not offer; O19 plays
// it, on a real Neon Auth.
//
//   node tests/e2e/accounts/plugin.e2e.mjs <evidence dir>, on a site built and started with NEON_AUTH_BASE_URL,
//   NEON_AUTH_COOKIE_SECRET, ACCOUNT_API_ORIGIN as run.sh does, and VEGA_MCP_ORIGIN=http://127.0.0.1:4300
//   VEGA_E2E_OWN_ADDRESS=1: the application is given the function's own address, as on the private beta, whose site stands
//   behind Vercel's sign-in (backend/assistant/FAILURE_MODES.md, M32)
//   VEGA_E2E_NEON_AUTH_URL=<its Auth URL>: a real Neon Auth in the stand-in's place. A throwaway project, never the live
//   one: accounts are made in it. The site and NEON_AUTH_BASE_URL then go by VEGA_E2E_SITE=http://localhost:3100, the one
//   host Neon lets through without https, and the OAuth server names that site's two pages and ADDRESS, registration on.
import http from "node:http";
import { mkdirSync, writeFileSync } from "node:fs";
import { createRequire } from "node:module";
import path from "node:path";
import { pathToFileURL } from "node:url";
import { startAuthStandIn } from "./auth-stand-in.mjs";
import { startAccountApiStandIn } from "./account-api-stand-in.mjs";
import { ACCESS_RULES } from "../../../backend/account/src/access-rules.mjs";
import { compileRules, decide } from "../../../backend/account/src/gate.mjs";
import { createKeyring } from "../../../backend/account/src/pass.mjs";
import { createApi } from "../../../backend/assistant/src/tools/api.mjs";
import { createMcp } from "../../../backend/assistant/src/mcp/server.mjs";
import { lambdaHandler } from "../../../backend/assistant/src/mcp/lambda.mjs";
import { createTokenVerifier } from "../../../backend/assistant/src/mcp/tokens.mjs";
import { fakeApi } from "../../../backend/assistant/test/fixtures/api.mjs";

const requireAssistant = createRequire(new URL("../../../backend/assistant/package.json", import.meta.url));
const { Client, StreamableHTTPClientTransport } = await import(pathToFileURL(requireAssistant.resolve("@modelcontextprotocol/client")).href);
const { chromium } = createRequire(import.meta.url)(process.env.PLAYWRIGHT || "playwright");
const OUT = path.resolve(process.argv[2] ?? "outputs/plugin-e2e");
mkdirSync(OUT, { recursive: true });
const SITE = process.env.VEGA_E2E_SITE || "http://127.0.0.1:3100";
const NEON = process.env.VEGA_E2E_NEON_AUTH_URL;
const ADDRESS = `${process.env.VEGA_E2E_OWN_ADDRESS ? "http://127.0.0.1:4300" : SITE}/mcp`;
const CALLBACK = "http://127.0.0.1:4400/callback";
/** The document Claude Code goes by: a public client, back on this device whatever the port. */
const CLAUDE_CODE = "https://claude.ai/oauth/claude-code-client-metadata";
const PASSWORD = "mot-de-passe-de-test-1";

const steps = [];
const record = (id, name, ok, actual) => {
  steps.push({ id, name, ok: Boolean(ok), actual });
  console.log(`${ok ? "ok " : "NOT OK"} ${id} ${name}${ok ? "" : `: ${String(JSON.stringify(actual)).slice(0, 900)}`}`);
};

const auth = NEON
  ? { url: NEON, jwksUrl: `${NEON}/.well-known/jwks.json`, close: async () => {} }
  : await startAuthStandIn({ port: 4100, siteOrigin: SITE, oauth: { loginPage: `${SITE}/autoriser/connexion`, consentPage: `${SITE}/autoriser`, resource: ADDRESS }, log: console.log });
const api = await startAccountApiStandIn({ port: 4200, authUrl: NEON || "https://auth.stand-in.test/neondb/auth", jwksUrl: auth.jwksUrl, siteOrigin: SITE });

// The MCP server behind its Function URL's adapter, reading the played API through the real gate.
const keyring = createKeyring({ current: "p1", keys: { p1: Buffer.alloc(32, 7) } });
const rules = compileRules(ACCESS_RULES);
const played = fakeApi().fetch;
const logs = [];
const serve = lambdaHandler(
  createMcp({
    store: api.store,
    api: createApi({
      origin: "https://read.test",
      keyring,
      async fetch(address, options) {
        const { pathname, searchParams } = new URL(address);
        const gate = decide({ method: "GET", path: pathname, params: [...searchParams.keys()], headers: options.headers }, { rules, keyring, now: Math.floor(Date.now() / 1000) });
        return gate.action === "respond" ? new Response(gate.body, { status: gate.status }) : played(address, options);
      },
    }),
    siteOrigin: SITE,
    address: ADDRESS,
    tokens: createTokenVerifier({ issuer: auth.url, address: ADDRESS }),
    log: (line) => logs.push(line),
  }),
);
const listen = (port, handler) =>
  new Promise((resolve) => {
    const server = http.createServer(handler);
    server.listen(port, "127.0.0.1", () => resolve(server));
  });
const mcp = await listen(4300, async (req, res) => {
  const chunks = [];
  for await (const chunk of req) chunks.push(chunk);
  const body = Buffer.concat(chunks);
  const out = await serve({ version: "2.0", rawPath: new URL(req.url, "http://x").pathname, headers: req.headers, requestContext: { http: { method: req.method } }, ...(body.length && { body: body.toString("base64"), isBase64Encoded: true }) });
  // As a Function URL does on a 401: the site's relay gives the header its name back, the function's own address does not.
  const { "www-authenticate": challenge, ...headers } = out.headers;
  res.writeHead(out.statusCode, { ...headers, ...(challenge && { "x-amzn-Remapped-WWW-Authenticate": challenge }) });
  res.end(out.body);
});
const callback = await listen(4400, (req, res) => res.end("<h1>application</h1>"));

/** An application, as the SDK asks for one: it holds what it is given and hands the browser an address. */
function application(name, clientMetadataUrl) {
  const kept = { state: `${name}-state` };
  return {
    kept,
    clientMetadataUrl,
    redirectUrl: CALLBACK,
    clientMetadata: { client_name: name, redirect_uris: [CALLBACK], grant_types: ["authorization_code", "refresh_token"], response_types: ["code"], token_endpoint_auth_method: "none" },
    state: () => kept.state,
    clientInformation: () => kept.client,
    saveClientInformation: (value) => void (kept.client = value),
    tokens: () => kept.tokens,
    saveTokens: (value) => void (kept.tokens = value),
    redirectToAuthorization: (url) => void (kept.url = url),
    saveCodeVerifier: (value) => void (kept.verifier = value),
    codeVerifier: () => kept.verifier,
    saveDiscoveryState: (value) => void (kept.discovery = value),
    discoveryState: () => kept.discovery,
  };
}
async function connect(app) {
  const transport = new StreamableHTTPClientTransport(new URL(ADDRESS), { authProvider: app });
  const client = new Client({ name: "e2e", version: "1.0.0" });
  try {
    await client.connect(transport);
    return { client, transport };
  } catch (error) {
    return { error, transport };
  }
}
const said = async (client, name, input) => {
  const { content, isError } = await client.callTool({ name, arguments: input });
  return { isError: Boolean(isError), value: JSON.parse(content[0].text) };
};

const browser = await chromium.launch();
const failures = [];
async function visit(lang = "fr-FR") {
  const context = await browser.newContext({ viewport: { width: 1280, height: 860 }, locale: lang, deviceScaleFactor: 2 });
  // The question on the audience has its own test, and would hide a part of the captures.
  await context.addInitScript(() => localStorage.setItem("vega.consent.v1", JSON.stringify({ measurement: false, at: new Date().toISOString() })));
  const page = await context.newPage();
  page.setDefaultTimeout(20_000);
  page.on("pageerror", (error) => failures.push(error.message.slice(0, 300)));
  return { context, page };
}
const back = (page) => page.waitForURL(`${CALLBACK}?**`).then(() => new URL(page.url()).searchParams);

async function signUp(email) {
  const answer = await fetch(`${auth.url}/sign-up/email`, { method: "POST", headers: { "content-type": "application/json", origin: SITE }, body: JSON.stringify({ email, password: PASSWORD, name: "Camille" }) });
  if (!answer.ok) throw new Error(`sign-up ${answer.status}`);
  return (await answer.json()).user.id;
}
const grant = async (id, level) => {
  await api.db.query("INSERT INTO account.accounts (account_id) VALUES ($1) ON CONFLICT DO NOTHING", [id]);
  await api.db.query("INSERT INTO account.grants (account_id, level, reason) VALUES ($1, $2, 'e2e')", [id, level]);
};

let failure = null;
try {
  const run = NEON ? `-${Date.now()}` : "";
  const PEOPLE = [
    { plan: "gratuit", level: 1, email: `gratuit${run}@example.test` },
    { plan: "Plus", level: 2, email: `plus${run}@example.test` },
    { plan: "Pro", level: 3, email: `pro${run}@example.test` },
  ];
  for (const person of PEOPLE) {
    person.id = await signUp(person.email);
    if (person.level > 1) await grant(person.id, person.level);
  }
  const seen = {};
  for (const { plan, level, email } of PEOPLE) {
    const app = application("Claude");
    const first = await connect(app);
    record(`O1 ${plan}`, "the address alone leads the application to the sign-in", first.error?.name === "UnauthorizedError" && app.kept.client?.client_id && app.kept.url?.href.startsWith(`${auth.url}/oauth2/authorize?`), String(first.error));
    record(`O2 ${plan}`, "it asks for this server's own token, and neither for a name nor for an e-mail", app.kept.url?.searchParams.get("resource") === ADDRESS && app.kept.url.searchParams.get("scope") === "openid offline_access", app.kept.url?.href);

    const { context, page } = await visit();
    await page.goto(app.kept.url.href);
    await page.waitForURL(`${SITE}/connexion?**`);
    await page.locator('input[type="email"]').first().fill(email);
    await page.locator('input[type="password"]').first().fill(PASSWORD);
    await page.locator('input[type="password"]').first().press("Enter");
    await page.waitForURL(`${SITE}/autoriser?**`);
    const allow = page.locator("main").getByRole("button", { name: "Autoriser", exact: true });
    await allow.waitFor();
    const text = await page.locator("main").innerText();
    record(`O3 ${plan}`, "signed in, the person reads who asks, for which account and where they go back", /Connecter Claude/.test(text) && text.includes(email) && /application de cet appareil/.test(text), text);
    if (level === 1) await page.screenshot({ path: path.join(OUT, "autoriser.png") });
    if (level === 2) {
      await page.setViewportSize({ width: 390, height: 844 });
      await page.screenshot({ path: path.join(OUT, "autoriser-telephone.png") });
      await page.emulateMedia({ colorScheme: "dark" });
      await page.screenshot({ path: path.join(OUT, "autoriser-telephone-sombre.png") });
      await page.emulateMedia({ colorScheme: "light" });
    }
    await allow.click();
    const answer = await back(page);
    record(`O4 ${plan}`, "accepted, they are back in the application with a code", answer.get("code") && answer.get("state") === app.kept.state, [...answer.keys()]);
    await first.transport.finishAuth(answer);
    const claims = JSON.parse(Buffer.from(app.kept.tokens.access_token.split(".")[1], "base64url").toString());
    record(`O5 ${plan}`, "the token names this server and its issuer", [claims.aud].flat().includes(ADDRESS) && claims.iss === auth.url && claims.exp - claims.iat <= 3600, { aud: claims.aud, iss: claims.iss });

    const { client, error } = await connect(app);
    if (error) throw error;
    const { tools } = await client.listTools();
    const player = await said(client, "fiche_joueur", { joueur: "p_aaaaa1" });
    const forecast = await said(client, "prevision_match", { match: "m_aaaaa3" });
    seen[plan] = { tools: tools.length, forecast: forecast.value };
    if (level === 1) {
      const { prompts } = await client.listPrompts();
      const { messages } = await client.getPrompt({ name: "preparer_match", arguments: {} });
      record("O17", "questions come with it, ready to pick", prompts.length === 5 && /ce soir/.test(prompts[0].title) && /calendrier/.test(messages[0].content.text), { prompts: prompts.map(({ title }) => title), messages });
      const best = await client.callTool({ name: "meilleurs_joueurs", arguments: { statistique: "buts", competitions: ["Ligue 1"] } });
      const view = await client.readResource({ uri: tools.find(({ name }) => name === "meilleurs_joueurs")._meta.ui.resourceUri });
      record("O18", "and the chart of a ranking, with its page", best._meta?.["agonetic/chart"]?.rows.length > 1 && view.contents[0].mimeType === "text/html;profile=mcp-app", best._meta);
    }
    record(`O6 ${plan}`, "the tools answer at the plan's level", tools.length === 12 && !player.isError && !forecast.isError && ("buts_attendus" in forecast.value) === level > 1 && /hors de l'offre/.test(forecast.value.reserve ?? "") === (level === 1), forecast.value);
    await client.close();

    if (level === 1) {
      // The same person adds a second application, signed in already: the agreement alone.
      const other = application("ChatGPT");
      const again = await connect(other);
      await page.goto(other.kept.url.href);
      await page.waitForURL(`${SITE}/autoriser?**`);
      // In the page itself: the cookies' banner has a button of the same name.
      await page.locator("main").getByRole("button", { name: "Refuser", exact: true }).click();
      const refused = await back(page);
      record("O7", "refused, the application is told and gets nothing", refused.get("error") === "access_denied" && !refused.get("code"), [...refused]);
      record("O8", "and it reads nothing", (await connect(other)).error && !other.kept.tokens, String(again.error));

      // Access ends: the application renews it by itself.
      const old = app.kept.tokens;
      if (old.refresh_token) {
        app.kept.tokens = { ...old, access_token: `${old.access_token.slice(0, -4)}AAAA` };
        const renewed = await connect(app);
        record("O9", "an access that ended is renewed without the person", !renewed.error && app.kept.tokens.access_token !== old.access_token, String(renewed.error));
        await renewed.client?.close();
      } else record("O9", "the application may stay connected", false, Object.keys(old));

      // The site's own session is no key to the server.
      await page.goto(`${SITE}/plugins`);
      const jwt = await page.evaluate(async () => (await (await fetch("/api/auth/token")).json()).token);
      const asked = await fetch(ADDRESS, { method: "POST", headers: { authorization: `Bearer ${jwt}`, "content-type": "application/json", accept: "application/json, text/event-stream" }, body: JSON.stringify({ jsonrpc: "2.0", id: 1, method: "tools/list" }) });
      record("O10", "the site's session does not open the server", jwt?.split(".").length === 3 && asked.status === 401, { status: asked.status, form: typeof jwt });

      // « Mon compte » says what reads with the account, and ends it.
      await page.goto(`${SITE}/compte#assistants`);
      const line = page.locator(".settings-key").filter({ has: page.getByText("Claude", { exact: true }) });
      const button = line.getByRole("button", { name: "Déconnecter", exact: true });
      await button.scrollIntoViewIfNeeded();
      const listed = await line.innerText();
      record("O15", "the account lists the application it let in, and not the one it refused", /Utilisée le/.test(listed) && (await button.count()) === 1 && (await page.getByText("ChatGPT", { exact: true }).count()) === 0, listed);
      await page.screenshot({ path: path.join(OUT, "mon-compte.png") });
      await button.click();
      const warned = await line.innerText();
      await page.screenshot({ path: path.join(OUT, "mon-compte-confirmer.png") });
      await button.click();
      await line.waitFor({ state: "detached" });
      // The token held is still good for Neon: it is the account that no longer lets the application in.
      const kept = app.kept.tokens.access_token;
      const cut = await fetch(ADDRESS, { method: "POST", headers: { authorization: `Bearer ${kept}`, "content-type": "application/json", accept: "application/json, text/event-stream" }, body: JSON.stringify({ jsonrpc: "2.0", id: 1, method: "tools/list" }) });
      record("O16", "disconnected, its next request is refused though its token has not ended", /tout de suite/.test(warned) && cut.status === 401, { warned, status: cut.status });
      const returning = application("Claude");
      returning.kept.client = app.kept.client;
      const asking = await connect(returning);
      await page.goto(returning.kept.url.href);
      await page.waitForURL(`${SITE}/autoriser?**`);
      await page.locator("main").getByRole("button", { name: "Autoriser", exact: true }).click();
      await asking.transport.finishAuth(await back(page));
      const comeback = await connect(returning);
      record("O16", "coming back, it asks for the agreement again, then reads", !comeback.error && (await comeback.client.listTools()).tools.length === 12, String(comeback.error));
      await comeback.client?.close();

      if (NEON) {
        // Named by its own document, without registering: the way of Claude today.
        const known = application("ignored", CLAUDE_CODE);
        const arriving = await connect(known);
        await page.goto(known.kept.url.href);
        await page.waitForURL(`${SITE}/autoriser?**`);
        await page.locator("main").getByRole("button", { name: "Autoriser", exact: true }).waitFor();
        const shown = await page.locator("main").innerText();
        await page.screenshot({ path: path.join(OUT, "autoriser-claude-code.png") });
        await page.locator("main").getByRole("button", { name: "Autoriser", exact: true }).click();
        await arriving.transport.finishAuth(await back(page));
        const reading = await connect(known);
        const count = reading.error ? 0 : (await reading.client.listTools()).tools.length;
        record("O19", "an application known by its document is named by it, and reads", known.kept.client.client_id === CLAUDE_CODE && /Claude Code/.test(shown) && count === 12, { client: known.kept.client, shown, error: String(reading.error) });
        await reading.client?.close();
      }

      await page.goto(`${SITE}/autoriser?client_id=x&exp=1&sig=x`);
      await page.locator("main").getByRole("alert").waitFor();
      record("O11", "a request out of time says so", /plus valable/.test(await page.locator("main").innerText()), await page.locator("main").innerText());
    }
    await context.close();
  }
  record("O12", "a free account and a paid one do not receive the same", JSON.stringify(seen.gratuit.forecast) !== JSON.stringify(seen.Plus.forecast), seen);
  const help = await visit();
  await help.page.goto(`${SITE}/plugins`);
  await help.page.getByRole("heading", { level: 1 }).waitFor();
  await help.page.screenshot({ path: path.join(OUT, "plugins.png"), fullPage: true });
  await help.page.setViewportSize({ width: 390, height: 844 });
  await help.page.screenshot({ path: path.join(OUT, "plugins-telephone.png") });
  record("O13", "no log line holds a token, an address or an account", !logs.some((line) => /eyJ|example\.test/.test(line) || PEOPLE.some(({ id }) => line.includes(id))), logs.slice(0, 3));
  record("O14", "no page error", failures.length === 0, failures);
} catch (error) {
  failure = error;
  console.log(error);
} finally {
  await browser.close();
  for (const server of [mcp, callback]) (server.closeAllConnections(), server.close());
  await auth.close();
  await api.close();
}
writeFileSync(path.join(OUT, "plugin.json"), JSON.stringify({ steps, failure: failure && String(failure) }, null, 2));
const bad = steps.filter((step) => !step.ok).length;
console.log(`${steps.length - bad} ok, ${bad} not ok${failure ? ", stopped before the end" : ""}`);
process.exit(bad || failure ? 1 : 0);
