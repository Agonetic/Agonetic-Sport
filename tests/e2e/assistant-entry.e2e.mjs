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
  title: "Qui a gagné hier ?",
  updatedAt: "2026-11-03T10:00:00Z",
};
const browser = await chromium.launch({
  executablePath: process.env.CHROMIUM_PATH,
});
try {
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
    let past = [PAST];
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
        return route.fulfill({
          contentType: "text/event-stream",
          body:
            `event: chart\ndata: ${JSON.stringify(CHART)}\n\n` +
            'event: text\ndata: {"text":"Réponse simulée"}\n\nevent: done\ndata: {"stop":"end","used":7,"resetsOn":"2027-01-04","kept":true}\n\n',
        });
      }
      const own = {
        "/api/account/assistant": () => ({
          level: 2,
          used: 0,
          resetsOn: "2027-01-04",
        }),
        "/api/account/conversations": () => ({ conversations: past }),
        "/api/account/conversations/open": ({ id }) => ({
          ...past.find((one) => one.id === id),
          turns: [
            { question: PAST.title, answer: "Paris.", stop: "end", steps: [] },
          ],
        }),
        "/api/account/conversations/delete": ({ id }) => {
          past = past.filter((one) => one.id !== id);
          return { deleted: true };
        },
      }[url.pathname];
      const reply = own
        ? [200, own(request.postDataJSON())]
        : account.answer(request.method(), url.pathname, null);
      if (reply) return route.fulfill({ status: reply[0], json: reply[1] });
      return route.continue();
    });

    const response = await page.goto(
      origin + "/assistant?q=" + encodeURIComponent(example),
      { waitUntil: "commit" },
    );
    assert.equal(response.status(), 200);
    const field = page.locator("main textarea");
    await field.waitFor();
    if (draft) await field.fill(draft);
    const ready = page.waitForResponse(origin + "/api/account/assistant");
    scripts.resolve();
    await ready;
    const expected = draft || example;
    assert.equal(
      await field.inputValue(),
      expected,
      "a draft typed before the page loads takes precedence",
    );
    assert.deepEqual(asked, []);
    await page.locator("main form button[type=submit]").click();
    await page.getByText("Réponse simulée").waitFor();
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
    const line = chart.locator("li").first();
    if (isPhone) await line.locator("b").tap();
    else await line.hover();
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
    const press = (button) => (isPhone ? button.tap() : button.click());
    const list = isPhone ? page.locator("dialog") : page.locator("main nav");
    const show = async () => {
      if (isPhone)
        await press(page.getByRole("button", { name: "Conversations" }));
      await list.waitFor();
    };
    await show();
    assert.match(await list.innerText(), /novembre 2026/i);
    await press(list.getByRole("button", { name: PAST.title, exact: true }));
    await page.getByText("Paris.").waitFor();
    assert.equal(await page.getByText("Réponse simulée").count(), 0);
    if (isPhone) assert.equal(await list.count(), 0, "closed once chosen");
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
    assert.equal(await list.count(), 0, "no list without a conversation");
    // The week used up in another tab: said with its day, and the conversation stays.
    await field.fill("Encore une");
    await page.locator("main form button[type=submit]").click();
    await page.getByText("Votre limite de la semaine est atteinte").waitFor();
    assert.match(await page.locator("main").innerText(), /4 janvier/);
    assert.equal(await field.count(), 0);
    // From a match's page: its question is written, not asked, and begins its own conversation. Asked, it leaves the
    // address, where the site's season stays.
    await page.goto(
      `${origin}/assistant?home=FC+Test&away=AS+Essai&date=2026-08-16&season=2026%2F2027`,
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
} finally {
  await browser.close();
}
