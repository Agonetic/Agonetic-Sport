// From a local assistant-enabled build: node tests/e2e/assistant-entry.e2e.mjs http://127.0.0.1:3306
// The person, the allowance and the streamed answer are all simulated.
import assert from "node:assert/strict";
import { createRequire } from "node:module";
import { accountStandIn } from "./support/account-stand-in.mjs";

const { chromium } = createRequire(import.meta.url)(
  process.env.PLAYWRIGHT_CORE || "playwright-core",
);
const { origin, hostname } = new URL(
  process.argv[2] || "http://127.0.0.1:3306",
);
assert.ok(
  ["localhost", "127.0.0.1", "[::1]"].includes(hostname),
  "use a local build",
);
/** Twelve scorers, each with less minutes than the one before: 360, 340… down to 140, so the last has the best rate. */
const CHART = {
  scope: ["Champions League", "2025/2026"],
  round: "quarts",
  minutes: 34,
  isWhole: true,
  measures: [{ key: "goals", base: "total" }],
  rows: Array.from({ length: 12 }, (_, index) => ({
    name: `Joueur ${index + 1}`,
    team: "Paris",
    page: "/joueurs/?id=p_000000",
    matches: 3,
    minutes: 360 - index * 20,
    values: [30 - index],
  })),
};
const PAST = {
  id: "00000000-0000-4000-8000-000000000001",
  title:
    "Compare les derniers résultats de Marseille et de Lyon en championnat, à domicile comme à l’extérieur.",
  updatedAt: "2026-11-03T10:00:00Z",
};
const browser = await chromium.launch({
  executablePath: process.env.CHROMIUM_PATH,
});
try {
  const failures = [];
  for (const [width, draft, example] of [
    [390, "Mes premiers mots", ""],
    [1280, "Mes propres mots", "Une suggestion"],
    [390, "", "Une suggestion"],
  ]) {
    const isPhone = width < 640;
    const page = await browser.newPage({
      viewport: { width, height: 844 },
      hasTouch: isPhone,
    });
    const account = accountStandIn();
    account.state.session = true;
    const asked = [];
    let past = [PAST],
      kept;
    const scripts = Promise.withResolvers();
    await page.addInitScript(() => {
      localStorage.setItem("vega.account.hint.v1", "1");
      localStorage.setItem(
        "vega.consent.v1",
        JSON.stringify({ measurement: false, at: new Date().toISOString() }),
      );
    });
    await page.route("**/*", async (route) => {
      const request = route.request();
      const url = new URL(request.url());
      if (url.origin !== origin) return route.abort();
      if (request.resourceType() === "script") await scripts.promise;
      if (url.pathname === "/api/assistant") {
        const { question, conversation } = request.postDataJSON();
        asked.push(question);
        assert.match(conversation, /^[0-9a-f-]{36}$/);
        if (asked.length > 1)
          return route.fulfill({
            status: 429,
            json: {
              ok: false,
              error: {
                code: "QUOTA_REACHED",
                scope: "week",
                level: 2,
                resetsOn: "2027-01-04",
              },
            },
          });
        kept = conversation;
        return route.fulfill({
          contentType: "text/event-stream",
          body: [
            [
              "step",
              {
                id: 1,
                tool: "meilleurs_joueurs",
                subject: "Champions League",
                measure: "goals",
              },
            ],
            ["step", { id: 2, tool: "fiche_joueur", subject: "Joueur 1" }],
            [
              "read",
              {
                id: 2,
                ok: true,
                found: [{ name: "Joueur 1", page: "/joueurs/?id=p_000000" }],
              },
            ],
            [
              "read",
              {
                id: 1,
                ok: true,
                found: [
                  { name: "Joueur 2", page: "/joueurs/?id=p_000001" },
                  { name: "Ailleurs", page: "https://evil.example/" },
                ],
              },
            ],
            ["chart", CHART],
            [
              "chart",
              {
                scope: ["Ligue 1", "2026/2027"],
                isWhole: true,
                measures: [{ key: "champion", unit: "percent" }],
                rows: [
                  { name: "Paris", values: [99.98], before: [100] },
                  { name: "Lyon", values: [0.02], before: [0] },
                ],
              },
            ],
            ["text", { text: "Réponse simulée" }],
            [
              "next",
              { questions: ["Et en Ligue 1 ?", "Et la saison dernière ?"] },
            ],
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
          used: 0,
          resetsOn: "2027-01-04",
        }),
        "/api/account/conversations": () => ({ conversations: past }),
        // The one just asked, a past one, or nobody's: the account does not say which.
        "/api/account/conversations/open": ({ id }) =>
          [kept, ...past.map((one) => one.id)].includes(id) && {
            id,
            turns: [
              {
                question: PAST.title,
                answer: "Paris.",
                stop: "end",
                // As a turn was kept before the reads said what they found.
                steps: [{ tool: "calendrier", subject: "PSG" }],
              },
            ],
          },
        "/api/account/conversations/delete": ({ id }) => {
          past = past.filter((one) => one.id !== id);
          return { deleted: true };
        },
      }[url.pathname];
      const answer = own?.(request.postDataJSON());
      const reply = own
        ? [answer ? 200 : 404, answer || { ok: false, error: {} }]
        : account.answer(request.method(), url.pathname, null);
      if (reply) return route.fulfill({ status: reply[0], json: reply[1] });
      return route.continue();
    });

    const response = await page.goto(
      origin + "/agon?new&q=" + encodeURIComponent(example),
      { waitUntil: "commit" },
    );
    assert.equal(response.status(), 200);
    const field = page.locator("main textarea");
    await field.waitFor();
    if (draft) await field.fill(draft);
    const ready = page.waitForResponse(origin + "/api/account/assistant");
    scripts.resolve();
    await ready;
    if (isPhone) {
      const buttons = page.locator("main header button, main ul li button");
      await page
        .getByRole("button", { name: "Conversations", exact: true })
        .waitFor();
      const short = await buttons.evaluateAll((items) =>
        items
          .filter((b) => b.offsetHeight && b.offsetHeight < 40)
          .map((b) => b.textContent),
      );
      if (short.length) failures.push([width, "opening controls", short]);
    }
    const expected = draft || example;
    assert.equal(
      await field.inputValue(),
      expected,
      "a draft typed before the page loads takes precedence",
    );
    assert.deepEqual(asked, []);
    await page.locator("main form button[type=submit]").click();
    await page.getByText("Réponse simulée").waitFor();
    // Kept, it has its own address, and the question left it. What was read is one line, opened by a click: each read
    // with its page and what it found, a page of another site left out.
    assert.equal(new URL(page.url()).pathname, `/agon/${kept}`);
    assert.equal(new URL(page.url()).search, "");
    const press = (button) => (isPhone ? button.tap() : button.click());
    const line = page.getByRole("button", { name: /^Meilleurs joueurs · / });
    const reads = page.locator("main article > ol");
    assert.match(await line.innerText(), /· Fiche du joueur · 1\s?s$/);
    assert.equal(await reads.count(), 0);
    await press(line);
    assert.deepEqual(await reads.locator("a").allInnerTexts(), [
      "Joueur 2",
      "Joueur 1",
    ]);
    assert.match(await reads.innerText(), /Champions League · Buts/);
    await press(line);
    assert.equal(await reads.count(), 0);
    assert.deepEqual(
      await page
        .getByRole("list", { name: "Pour continuer" })
        .getByRole("button")
        .allInnerTexts(),
      ["Et en Ligue 1 ?", "Et la saison dernière ?"],
    );
    // The week: a ring alone, its figures over the field for a mouse, the keyboard or a finger.
    const week = page.locator("main form button[type=button]");
    const figures = page.getByRole("tooltip");
    await week.waitFor();
    assert.equal(
      await week.locator("circle").last().getAttribute("stroke-dasharray"),
      "7 100",
    );
    const ways = isPhone
      ? [[() => week.tap(), () => field.tap()]]
      : [
          [() => week.hover(), () => page.mouse.move(0, 0)],
          [() => field.press("Tab"), () => page.keyboard.press("Escape")],
        ];
    for (const [open, shut] of ways) {
      assert.equal(await figures.count(), 0);
      await open();
      assert.match(await figures.innerText(), /7\s%[^]*4 janvier/);
      const box = await figures.boundingBox();
      assert.ok(box.x >= 0 && box.x + box.width <= width, "in the screen");
      await shut();
      await figures.waitFor({ state: "detached" });
    }
    // The chart: its lines, another measure, more minutes, a line's own figures, and all of it kept by a reload.
    const chart = page.getByRole("figure", { name: /Buts · Champions League/ });
    const chances = page.getByRole("figure", { name: /Champion · Ligue 1/ });
    const labels = await chances.locator("li b").allInnerTexts();
    assert.deepEqual(labels.map((label) => label.replace(/\s/g, "")), [
      "100,0%→>99,9%",
      "0,0%→<0,1%",
    ]);
    for (const label of await chances.locator("li b").all()) {
      const box = await label.boundingBox();
      const bounds = await chances.boundingBox();
      assert.ok(box.x + box.width <= bounds.x + bounds.width + 1, `forecast past the chart at ${width}px`);
    }
    const names = () => chart.locator("li a").allInnerTexts();
    assert.equal((await names()).length, 10);
    assert.equal((await names())[0], "Joueur 1");
    // A finger all along on a phone: a mouse left over a line would open it.
    const per90 = chart.getByRole("button", { name: "Par 90 min" });
    await (isPhone ? per90.tap() : per90.click());
    assert.equal((await names())[0], "Joueur 12", "the least minutes");
    await chart.getByRole("slider").fill("200");
    assert.equal((await names())[0], "Joueur 9");
    assert.equal((await names()).length, 9);
    const first = chart.locator("li").first();
    if (isPhone) await first.locator("b").tap();
    else await first.hover();
    // Hidden from screen readers, which find these figures on every line.
    const said = chart.locator("[role=tooltip]");
    assert.match(await said.innerText(), /3 matchs · 200 minutes · Total : 22/);
    const bubble = await said.boundingBox();
    assert.ok(bubble.x >= 0 && bubble.x + bubble.width <= width);
    // What is on the screen as a picture, which says its measure and its minutes: the phone's share sheet, a file where
    // there is a mouse.
    const share = chart.getByRole("button", { name: "Partager en image" });
    const file = /^agonetic-buts-par-90-min-champions-league-.*\.png$/;
    if (isPhone) {
      await page.evaluate(() => {
        navigator.canShare = () => true;
        navigator.share = async ({ files: [{ name, type, size }] }) =>
          (window.shared = [name, type, size]);
      });
      await share.tap();
      const shared = await page.waitForFunction(() => window.shared);
      const [name, type, size] = await shared.jsonValue();
      assert.match(name, file);
      assert.ok(type === "image/png" && size > 10_000, `${type} ${size}`);
    } else {
      const [saved] = await Promise.all([
        page.waitForEvent("download"),
        share.click(),
      ]);
      assert.match(saved.suggestedFilename(), file);
    }
    await page.reload();
    await page.getByText("Réponse simulée").waitFor();
    assert.equal((await names()).length, 10);
    assert.deepEqual(asked, [expected]);
    // The past conversations: beside the page on a computer, in a panel on a phone. The new one went first by itself;
    // the account's list, read again by the reload, does not have it in this stand-in.
    const list = isPhone ? page.locator("dialog") : page.locator("main nav");
    const show = async () => {
      if (isPhone)
        await press(page.getByRole("button", { name: "Conversations" }));
      await list.waitFor();
    };
    await show();
    assert.match(await list.innerText(), /novembre 2026/i);
    const pastQuestion = list.getByRole("button", {
      name: PAST.title,
      exact: true,
    });
    if (await pastQuestion.evaluate((el) => el.scrollWidth > el.clientWidth))
      failures.push([width, "cut conversation title"]);
    await press(pastQuestion);
    await page.getByText("Paris.").waitFor();
    assert.equal(await page.getByText("Réponse simulée").count(), 0);
    if (isPhone) assert.equal(await list.count(), 0, "closed once chosen");
    // At its own address, whatever tab opens it; the browser's own buttons go from one to the other.
    assert.equal(new URL(page.url()).pathname, `/agon/${PAST.id}`);
    await page.getByRole("button", { name: "Calendrier, PSG" }).waitFor();
    await page.goBack();
    await page.waitForURL(`**/agon/${kept}`);
    await page.goForward();
    await page.waitForURL(`**/agon/${PAST.id}`);
    await page.getByText("Paris.").waitFor();
    await page.evaluate(() => sessionStorage.clear());
    await page.reload();
    await page.getByText("Paris.").waitFor();
    // Deleted in two steps; the one on the page leaves it too.
    await show();
    const bin = list.getByRole("button", { name: /^Supprimer : / });
    if (!isPhone) await list.locator("li").hover();
    await press(bin);
    await press(list.getByRole("button", { name: "Annuler" }));
    assert.equal(past.length, 1);
    if (!isPhone) await list.locator("li").hover();
    await press(bin);
    await press(list.getByRole("button", { name: "Supprimer", exact: true }));
    await page.getByText("Paris.").waitFor({ state: "detached" });
    assert.equal(past.length, 0);
    assert.equal(new URL(page.url()).pathname, "/agon");
    assert.equal(await list.count(), 0, "no list without a conversation");
    // The week used up in another tab: said with its day, and the conversation stays.
    await field.fill("Encore une");
    await page.locator("main form button[type=submit]").click();
    await page.getByText("Votre limite de la semaine est atteinte").waitFor();
    assert.match(await page.locator("main").innerText(), /4 janvier/);
    assert.equal(await field.count(), 0);
    // An address that is nobody's, or another account's: said, on a new conversation. The first address still leads here.
    await page.goto(`${origin}/agon/${PAST.id}`);
    await page.getByText("Cette conversation n’existe plus.").waitFor();
    assert.equal(new URL(page.url()).pathname, "/agon");
    await page.goto(`${origin}/assistant?season=2026%2F2027`);
    assert.equal(page.url().slice(origin.length), "/agon?season=2026%2F2027");
    // From a match's page: its question is written, not asked, and begins its own conversation. Asked, it leaves the
    // address, where the site's season stays.
    await page.goto(
      `${origin}/agon?home=FC+Test&away=AS+Essai&date=2026-08-16&season=2026%2F2027`,
    );
    await page.waitForFunction(
      () => document.querySelector("main textarea")?.value,
    );
    assert.equal(
      await field.inputValue(),
      "Que faut-il retenir de FC Test – AS Essai, le 16 août 2026 ?",
    );
    assert.equal(asked.length, 2);
    assert.equal(await page.locator("main article").count(), 0);
    await page.locator("main form button[type=submit]").click();
    await page.getByText("Votre limite de la semaine est atteinte").waitFor();
    assert.equal(new URL(page.url()).search, "?season=2026%2F2027");
    console.log(
      width,
      draft ? "draft" : "suggestion",
      "kept, sent once, restored; its past opened then deleted; its week used up",
    );
    await page.close();
  }
  // The weekly allowance is optional on entry. The signed-in reader can
  // already ask while it is in flight. A later reply belongs to that read,
  // not to the question just settled.
  for (const [width, opening] of [
    [390, "offline"],
    [1280, "offline"],
    [390, "late"],
    [1280, "late-free"],
    [390, "late-during-free"],
    [390, "free"],
    [390, "denied"],
    [1280, "limit"],
    [390, "spent"],
    [1280, "late-limit"],
    [390, "late-denied"],
  ]) {
    const page = await browser.newPage({ viewport: { width, height: 844 } });
    const account = accountStandIn();
    account.state.session = true;
    const waits = opening.startsWith("late");
    const unavailable = !waits && opening !== "free";
    const denied = opening.endsWith("denied");
    const limit = opening.endsWith("limit");
    const release = Promise.withResolvers();
    const answer = Promise.withResolvers();
    const sent = [];
    const resetsOn = new Date(Date.now() + 7 * 86400_000)
      .toISOString()
      .slice(0, 10);
    try {
      await page.addInitScript(() => {
        localStorage.setItem("vega.account.hint.v1", "1");
        localStorage.setItem(
          "vega.consent.v1",
          JSON.stringify({ measurement: false, at: new Date().toISOString() }),
        );
      });
      await page.route("**/*", async (route) => {
        const request = route.request();
        const url = new URL(request.url());
        if (url.origin !== origin) return route.abort();
        if (url.pathname === "/api/account/assistant") {
          if (waits) await release.promise;
          if (unavailable)
            return route.fulfill({ status: 503, json: { ok: false } });
          return route.fulfill({
            json: {
              level: opening.endsWith("free") ? 1 : 2,
              used: 0,
              resetsOn,
            },
          });
        }
        if (url.pathname === "/api/assistant") {
          sent.push(request.postDataJSON().question);
          if (opening === "late-during-free") await answer.promise;
          if (denied || limit)
            return route.fulfill({
              status: denied ? 403 : 429,
              json: {
                ok: false,
                error: denied
                  ? { code: "LEVEL_REQUIRED" }
                  : {
                      code: "QUOTA_REACHED",
                      scope: "week",
                      level: 3,
                      resetsOn,
                    },
              },
            });
          const used = opening === "spent" ? 100 : sent.length * 7;
          return route.fulfill({
            contentType: "text/event-stream",
            body: `event: text\ndata: {"text":"Réponse ${sent.length}"}\n\nevent: done\ndata: ${JSON.stringify({ stop: "end", kept: true, used, resetsOn })}\n\n`,
          });
        }
        if (url.pathname === "/api/account/conversations")
          return route.fulfill({ json: { conversations: [] } });
        if (url.pathname === "/api/account/alerts")
          return route.fulfill({ json: { alerts: [], max: 3 } });
        const reply = account.answer(request.method(), url.pathname, null);
        if (reply) return route.fulfill({ status: reply[0], json: reply[1] });
        return route.continue();
      });
      const started = page.waitForRequest(origin + "/api/account/assistant");
      const read = page.waitForResponse(origin + "/api/account/assistant");
      await page.goto(origin + "/agon?new", { waitUntil: "domcontentloaded" });
      await started;
      const field = page.locator("main textarea");
      const offer = page.getByText(
        "Agon est compris dans les offres Plus et Pro.",
      );
      if (opening === "free") {
        await offer.waitFor();
        assert.equal(await field.count(), 0);
        assert.deepEqual(sent, []);
        continue;
      }
      if (unavailable) await read;
      await field.fill("Qui a gagné ?");
      const submitted = page.waitForRequest(origin + "/api/assistant");
      await field.press("Enter");
      await submitted;
      if (opening === "late-during-free") {
        release.resolve();
        await (await read).finished();
        await page.evaluate(
          () =>
            new Promise((resolve) =>
              requestAnimationFrame(() =>
                requestAnimationFrame(() => resolve()),
              ),
            ),
        );
        assert.equal(
          await field.count(),
          1,
          "the reader must still be able to stop the answer",
        );
        answer.resolve();
      }
      const spent = page.getByText("Votre limite de la semaine est atteinte");
      if (denied) await offer.waitFor();
      else if (limit) await spent.waitFor();
      else await page.getByText("Réponse 1", { exact: true }).first().waitFor();
      release.resolve();
      await (await read).finished();
      await page.waitForLoadState("networkidle");
      if (denied || limit || opening === "spent") {
        assert.equal(await field.count(), 0, "the server closed access");
        assert.equal(await offer.count(), Number(denied));
        assert.equal(await spent.count(), Number(!denied));
        if (!denied)
          assert.equal(
            await page
              .locator('main [role="status"] a[href*="/offres"]')
              .count(),
            0,
          );
        assert.deepEqual(sent, ["Qui a gagné ?"]);
        console.log(width, opening, "the latest server decision stands");
        continue;
      }
      assert.equal(
        await field.count(),
        1,
        "paid reader lost the question field",
      );
      assert.equal(await offer.count(), 0);
      assert.equal(
        await page
          .locator("main form")
          .getByRole("button", { name: /\b7\s*%/ })
          .count(),
        1,
        "usage went back to its earlier value",
      );
      await field.fill("Et le score ?");
      await field.press("Enter");
      await page.getByText("Réponse 2", { exact: true }).first().waitFor();
      assert.deepEqual(sent, ["Qui a gagné ?", "Et le score ?"]);
      console.log(
        width,
        opening,
        "the reader kept the latest usage and could ask twice",
      );
    } catch (error) {
      failures.push([width, opening, error.message]);
    } finally {
      release.resolve();
      answer.resolve();
      await page.close();
    }
  }
  assert.deepEqual(failures, []);
} finally {
  await browser.close();
}
