// From a local assistant-enabled build or dev server: node tests/e2e/assistant-alerts.e2e.mjs http://localhost:3306 [folder]
// The alerts beside Agon (AssistantConversations.jsx): one asked for in a conversation shows there with whom it found, goes
// in two steps, here and in « Mon compte », where the e-mails lead (account/AccountAlerts.jsx). The person and the answers are simulated. `folder`: pictures.
import assert from "node:assert/strict";
import { createRequire } from "node:module";
import { accountStandIn } from "./support/account-stand-in.mjs";

const { chromium } = createRequire(import.meta.url)(
  process.env.PLAYWRIGHT_CORE || "playwright-core",
);
const { origin, hostname } = new URL(
  process.argv[2] || "http://localhost:3306",
);
assert.ok(
  ["localhost", "127.0.0.1", "[::1]"].includes(hostname),
  "use a local build",
);
const folder = process.argv[3];
const QUESTION = "Préviens-moi quand un jeune explose en Ligue 2";
const TITLE = "Un jeune explose en Ligue 2";
const id = (n) => `00000000-0000-4000-8000-00000000000${n}`;
const HELD = [
  {
    id: id(1),
    title: "Un jeune s’impose en Ligue 1",
    createdAt: "2026-12-20T10:00:00Z",
    found: 2,
    last: {
      at: "2026-12-28T21:15:00Z",
      names: ["Khalil Ayari", "Ayyoub Bouaddi"],
    },
  },
  {
    id: id(2),
    title: "Les buts et les passes décisives d’Ousmane Dembélé",
    createdAt: "2026-12-21T10:00:00Z",
    found: 0,
  },
];
const PAST = [
  ["Compare Ousmane Dembélé et Bukayo Saka", "2026-12-30T18:00:00Z"],
  ["Quelles chances Arsenal a-t-il d’être champion ?", "2026-12-29T18:00:00Z"],
  ["Qui marque le plus en Ligue 1 cette saison ?", "2026-12-22T18:00:00Z"],
].map(([title, updatedAt], index) => ({ id: id(5 + index), title, updatedAt }));
const ANSWER = `C’est fait : je t’écris dès qu’un joueur de 22 ans ou moins explose en Ligue 2. Je regarde toutes les heures.

Deux y sont déjà, donc pas d’e-mail pour eux :

| Joueur | Âge | Club | Avant | Maintenant |
|---|--:|---|--:|--:|
| [Naoufel El Hannach](/joueurs/?id=p_000001) | 20 | Montpellier | 51,4 | 57,9 |
| [Ivan M’Bahia](/joueurs/?id=p_000002) | 21 | Clermont | 46,1 | 56,0 |

« Exploser », ici : une note moyenne d’au moins 55 sur les cinq derniers matchs, et 5 points de plus que sur les cinq d’avant.`;

const browser = await chromium.launch({
  executablePath: process.env.CHROMIUM_PATH,
});
try {
  for (const [width, colorScheme] of [
    [1360, "light"],
    [390, "dark"],
  ]) {
    const isPhone = width < 640;
    const context = await browser.newContext({
      viewport: { width, height: isPhone ? 844 : 900 },
      hasTouch: isPhone,
      colorScheme,
      deviceScaleFactor: 2,
    });
    const page = await context.newPage();
    const account = accountStandIn();
    account.state.session = true;
    let alerts = HELD,
      max = 5,
      isDown = false;
    await page.addInitScript((theme) => {
      localStorage.setItem("vega.account.hint.v1", "1");
      localStorage.setItem("vega-theme", theme);
      localStorage.setItem(
        "vega.consent.v1",
        JSON.stringify({ measurement: false, at: new Date().toISOString() }),
      );
    }, colorScheme);
    await page.route("**/*", async (route) => {
      const request = route.request();
      const url = new URL(request.url());
      if (url.origin !== origin) return route.abort();
      if (url.pathname === "/api/assistant") {
        alerts = [
          {
            id: id(3),
            title: TITLE,
            createdAt: "2026-12-31T10:00:00Z",
            found: 0,
          },
          ...alerts,
        ];
        const found = [
          { name: "Naoufel El Hannach", page: "/joueurs/?id=p_000001" },
          { name: "Ivan M’Bahia", page: "/joueurs/?id=p_000002" },
        ];
        return route.fulfill({
          contentType: "text/event-stream",
          body: [
            ["step", { id: 1, tool: "creer_alerte", subject: "Ligue 2" }],
            ["read", { id: 1, ok: true, found }],
            ["text", { text: ANSWER }],
            [
              "done",
              { stop: "end", used: 7, resetsOn: "2027-01-04", kept: true },
            ],
          ]
            .map(
              ([name, data]) =>
                `event: ${name}\ndata: ${JSON.stringify(data)}\n\n`,
            )
            .join(""),
        });
      }
      const own = {
        "/api/account/assistant": () => ({
          level: 2,
          used: 6,
          resetsOn: "2027-01-04",
        }),
        "/api/account/conversations": () => ({ conversations: PAST }),
        // Where the MCP server is on too, as on the beta.
        "/api/account/keys": () => ({ level: 2, keys: [], apps: [], max: 5 }),
        "/api/account/alerts": () => ({ level: 2, max, alerts }),
        "/api/account/alerts/delete": ({ id }) => {
          if (isDown) return null;
          alerts = alerts.filter((one) => one.id !== id);
          return { deleted: true };
        },
      }[url.pathname];
      const answer = own?.(request.postDataJSON());
      const reply = own
        ? [answer ? 200 : 503, answer || { ok: false, error: {} }]
        : account.answer(request.method(), url.pathname, null);
      if (reply) return route.fulfill({ status: reply[0], json: reply[1] });
      return route.continue();
    });
    const picture = (name) =>
      folder &&
      page.screenshot({
        path: `${folder}/${name}-${isPhone ? "phone" : "desk"}-${colorScheme}.png`,
      });
    const press = (button) => (isPhone ? button.tap() : button.click());
    const list = isPhone ? page.locator("dialog") : page.locator("main nav");
    const watched = list.locator("section").first();
    const titles = () =>
      watched.locator("li p").evaluateAll((all) => all.map((one) => one.title));

    await page.goto(`${origin}/agon`);
    if (isPhone)
      await press(page.getByRole("button", { name: "Conversations" }));
    await watched.locator("li").first().waitFor();
    assert.deepEqual(
      await titles(),
      HELD.map((one) => one.title),
    );
    const words = await watched.innerText();
    assert.match(words, /^Alertes/i);
    assert.match(words, /28 déc\. · Khalil Ayari, Ayyoub Bouaddi/);
    assert.match(words, /Rien de nouveau/);
    if (isPhone) await press(list.getByRole("button", { name: "Fermer" }));

    // Asked for in a conversation, it is there once the answer is.
    await page.locator("main textarea").fill(QUESTION);
    await press(page.locator("main form button[type=submit]"));
    await page.getByText("C’est fait").waitFor();
    await page
      .getByRole("button", {
        name: /^Création de l’alerte, Ligue 2|^Création de l’alerte · /,
      })
      .waitFor();
    await picture("answer");
    if (isPhone)
      await press(page.getByRole("button", { name: "Conversations" }));
    await watched.getByText(TITLE).waitFor();
    await picture("list");
    assert.equal((await titles()).length, 3);

    // Gone in two steps; back in its place when the account did not answer.
    const erase = async () => {
      const line = watched.locator("li").first();
      if (!isPhone) await line.hover();
      await press(line.getByRole("button", { name: `Supprimer : ${TITLE}` }));
    };
    await erase();
    await picture("erase");
    await press(watched.getByRole("button", { name: "Annuler" }));
    assert.equal(alerts.length, 3);
    isDown = true;
    await erase();
    await press(
      watched.getByRole("button", { name: "Supprimer", exact: true }),
    );
    await list.getByRole("alert").waitFor();
    assert.equal((await titles()).length, 3);
    isDown = false;
    await erase();
    await press(
      watched.getByRole("button", { name: "Supprimer", exact: true }),
    );
    await watched.getByText(TITLE).waitFor({ state: "detached" });
    assert.equal(alerts.length, 2);

    // Six of them: four, then all. Without a plan, they say they are paused.
    alerts = Array.from({ length: 6 }, (_, n) => ({
      ...HELD[n % 2],
      id: id(n),
      title: `Alerte ${n}`,
    }));
    max = 0;
    await page.goto(`${origin}/agon`);
    if (isPhone)
      await press(page.getByRole("button", { name: "Conversations" }));
    await watched.locator("li").first().waitFor();
    assert.equal((await titles()).length, 4);
    await press(watched.getByRole("button", { name: "Voir plus" }));
    assert.equal((await titles()).length, 6);
    assert.equal(
      await watched.getByText("En pause, sans offre Plus ou Pro").count(),
      6,
    );
    assert.equal(
      await page.evaluate(
        () => document.documentElement.scrollWidth > innerWidth,
      ),
      false,
    );

    // Where an e-mail leads: the same alerts in the account's settings, deleted in two steps too.
    alerts = HELD;
    max = 5;
    await page.goto(`${origin}/compte#assistants`);
    const part = page.locator("#assistants");
    const rows = part.locator(".settings-row");
    await part.getByText(HELD[0].title).waitFor();
    assert.match(
      await rows.first().innerText(),
      /Alerte Agon · 28 déc\. · Khalil Ayari, Ayyoub Bouaddi/,
    );
    await rows.first().scrollIntoViewIfNeeded();
    await picture("account");
    const bin = part.getByRole("button", {
      name: `Supprimer : ${HELD[0].title}`,
    });
    await press(bin);
    await press(part.getByRole("button", { name: "Annuler" }));
    assert.equal(alerts.length, 2);
    await press(bin);
    isDown = true;
    await press(bin);
    await part.getByText("Le serveur n’a pas répondu.").waitFor();
    assert.equal(await part.getByText(/^Alerte Agon/).count(), 2);
    isDown = false;
    await press(bin);
    await part.getByText(HELD[0].title).waitFor({ state: "detached" });
    assert.equal(alerts.length, 1);
    await context.close();
  }
  console.log("alerts: ok");
} finally {
  await browser.close();
}
