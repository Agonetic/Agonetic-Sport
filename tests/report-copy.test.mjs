import test from "node:test";
import assert from "node:assert/strict";
import { openPage } from "./support/drive-component.mjs";
import { tree } from "./support/render-tree.mjs";
import { React } from "./support/render-component.mjs";

async function openReport(t) {
  const page = openPage(t);
  const old = Object.getOwnPropertyDescriptor(navigator, "clipboard");
  const browser = { writeText: async () => {} };
  Object.defineProperty(navigator, "clipboard", {
    configurable: true,
    value: browser,
  });
  t.after(() => {
    if (old) Object.defineProperty(navigator, "clipboard", old);
    else delete navigator.clipboard;
  });
  const report = {
    id: "t_123abc",
    kind: "club",
    club: { name: "Nice" },
    record: { wins: 1, draws: 0, losses: 0 },
  };
  let lang = "en";
  const load = tree({
    "i18n/I18nProvider.jsx": {
      useI18n: () => ({ lang, t: (key) => key, td: (key) => lang + key }),
    },
    "next/navigation": {
      useSearchParams: () => new URLSearchParams({ id: report.id }),
    },
    "hooks/FootballContext.jsx": {
      useFootballData: () => ({ href: () => "/" }),
    },
    "services/resources.js": { useResource: () => ({ value: report }) },
    "components/UI.jsx": { Card: () => null, Segments: () => null },
    "components/Layout.jsx": () => null,
    "components/BackLink.jsx": () => null,
  });
  const parent = await page.mount(load("views/ReportPage.jsx").default);
  const view = parent.find((el) => el.props.report === report);
  const thread = await page.mount(view.type, view.props);
  const button = () => thread.find((el) => el.type === "button");
  return {
    browser,
    text: () => thread.find((el) => el.type === "textarea").props.value,
    startCopy: () => button().props.onClick(),
    copy: () =>
      React.act(async () => {
        await button().props.onClick();
      }),
    label: () => button().props.children,
    change: (language) => {
      lang = language;
      return thread.render({ ...view.props, lang });
    },
  };
}

test("a successful copy applies only to the report text that was written", async (t) => {
  const view = await openReport(t);
  let written;
  view.browser.writeText = async (value) => {
    written = value;
  };
  await view.copy();
  assert.equal(written, view.text());
  assert.equal(view.label(), "report.copied");
  await view.change("fr");
  assert.notEqual(written, view.text());
  assert.equal(view.label(), "report.copyText");
});

test("a denied or missing clipboard keeps the text available for manual copying", async (t) => {
  const view = await openReport(t);
  const message = view.text();
  for (const write of [
    async () => {
      throw new Error("denied");
    },
    undefined,
  ]) {
    view.browser.writeText = async () => {};
    await view.copy();
    assert.equal(view.label(), "report.copied");
    view.browser.writeText = write;
    await view.copy();
    assert.equal(view.label(), "report.copyText");
    assert.equal(view.text(), message);
  }
});

test("an older clipboard response cannot confirm a later refused copy", async (t) => {
  const view = await openReport(t);
  const first = Promise.withResolvers();
  view.browser.writeText = () => first.promise;
  await React.act(async () => {
    const earlier = view.startCopy();
    view.browser.writeText = async () => {
      throw new Error("denied");
    };
    await view.startCopy();
    first.resolve();
    await earlier;
  });
  assert.equal(view.label(), "report.copyText");
});
