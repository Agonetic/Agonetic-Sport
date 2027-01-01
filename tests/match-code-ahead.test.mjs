// The first match a visitor opens waited for the match page's code, asked for in stages after the tap.
// NavigationPrefetch reads it ahead for a visitor who scrolls through the matches, asks for it at once when a
// match is opened, and a finger that lands on a link to scroll no longer downloads that link's page.
import test from "node:test";
import assert from "node:assert/strict";
import fs from "node:fs/promises";
import path from "node:path";
import v8 from "node:v8";
import vm from "node:vm";
import { compile, root, src } from "./support/render-component.mjs";

const HOME = "https://vega.example/";
const MATCH = "/matchs?id=m_Ab12Cd&tab=results";
const MANIFEST = {
  storage: "aws-relational",
  publicationVersion: "7",
  seasons: [{ id: "2026/2027", chunks: [] }],
  capabilities: { actorSummary: true, compactReads: { player: true, club: true } },
};
const routes = await src("services/route-data.js");
const navigation = await src("services/navigation-prefetch.js");

const link = (href, attributes = {}) => {
  const element = {
    href: new URL(href, HOME).href,
    target: attributes.target || "",
    hasAttribute: (name) => name in attributes,
    contains: () => false,
  };
  element.closest = () => element;
  return element;
};

/** The component on a page, with its events, timers and what it asked for. */
async function mount(t, { address = HOME, connection, idle = true, readyState = "complete", links = [], read } = {}) {
  const listeners = {};
  const on = (type, run) => (listeners[type] ??= new Set()).add(run);
  const off = (type, run) => listeners[type]?.delete(run);
  const asked = { routes: [], data: [], code: [], actors: [] };
  // What the read ahead was given to ask before each of its steps, and whether it has finished.
  const ahead = { calm: null, finished: true };
  const page = { readyState, scrollY: 200 };
  const saved = Object.fromEntries(
    ["window", "document", "navigator", "location"].map((name) => [
      name,
      Object.getOwnPropertyDescriptor(globalThis, name),
    ]),
  );
  const define = (name, value) => Object.defineProperty(globalThis, name, { value, configurable: true, writable: true });
  define("location", new URL(address));
  define("navigator", connection ? { connection } : {});
  define("document", {
    addEventListener: on,
    removeEventListener: off,
    get readyState() {
      return page.readyState;
    },
    querySelectorAll: () => links,
  });
  define("window", {
    addEventListener: on,
    removeEventListener: off,
    innerHeight: 844,
    get scrollY() {
      return page.scrollY;
    },
    ...(idle ? { requestIdleCallback: (run) => setTimeout(run, 0) } : {}),
  });
  t.mock.timers.enable({ apis: ["setTimeout"] });
  const undo = [];
  const { default: NavigationPrefetch } = await compile("components/NavigationPrefetch.jsx", {
    react: { useRef: (current) => ({ current }), useEffect: (run) => undo.push(run()) },
    "next/navigation": { useRouter: () => ({ prefetch: (target) => asked.routes.push(target) }) },
    "../hooks/FootballContext.jsx": {
      useFootball: () => ({ season: "2026/2027", preferences: {}, manifest: MANIFEST }),
    },
    "../services/navigation-prefetch.js": {
      ...navigation,
      prefetchNavigationIntent: read ?? (async (intent) => asked.data.push(intent.id)),
    },
    "../services/route-data.js": routes,
    "../services/page-code.js": {
      loadPlayerProfile: async () => asked.code.push("profile"),
      readCodeAhead: async (kind, calm) => {
        asked.code.push(`ahead ${kind}`);
        ahead.calm = calm;
        return ahead.finished;
      },
      readOpenedMatchCode: (tab) => asked.code.push(`opened ${tab}`),
      readOpenedActor: ({ kind, params }, first) => {
        const id = params.player || params.team;
        asked.actors.push(`${kind} ${id}${first ? "" : ", another tab"}`);
        return () => asked.actors.push(`let ${id} go`);
      },
    },
  });
  NavigationPrefetch();
  t.after(() => {
    for (const stop of undo) stop?.();
    for (const [name, descriptor] of Object.entries(saved))
      if (descriptor) Object.defineProperty(globalThis, name, descriptor);
      else delete globalThis[name];
  });
  const fire = (type, target, event = {}) => {
    for (const run of [...(listeners[type] || [])]) run({ type, target, ...event });
  };
  return { asked, ahead, fire, page, listeners, undo, wait: (ms) => t.mock.timers.tick(ms) };
}

test("replacing a hovered list or search panel without a leave event releases its links", async (t) => {
  v8.setFlagsFromString("--expose-gc");
  const collect = vm.runInNewContext("gc");
  const { fire, wait, asked } = await mount(t);
  const removed = [];
  function replace(type) {
    const target = link("/joueurs?id=p_Ab12Cd");
    fire(type, target, { pointerType: type === "pointerdown" ? "touch" : "mouse" });
    removed.push(new WeakRef(target));
  }
  // The keyboard changes tabs while the mouse is still over the list. The header stays mounted.
  for (let i = 0; i < 20; i++) {
    replace("pointerover");
    wait(100);
    replace("focusin");
  }
  replace("pointerdown");
  assert.deepEqual(asked.routes, ["/joueurs?id=p_Ab12Cd"]);
  for (let i = 0; i < 3; i++) {
    await new Promise((resolve) => setImmediate(resolve));
    collect();
  }
  assert.equal(removed.filter((ref) => ref.deref()).length, 0);
});

test("focus replaces the hover delay, and leaving cancels a read unless the link was pressed", async (t) => {
  const reads = [];
  const { fire, wait, asked, undo } = await mount(t, {
    read: (intent, { signal }) => new Promise((resolve) => {
      reads.push(signal);
      signal.addEventListener("abort", resolve, { once: true });
    }),
  });
  const target = link(MATCH);
  const turn = () => new Promise((resolve) => setImmediate(resolve));
  fire("pointerover", target);
  wait(99);
  assert.deepEqual(asked.routes, []);
  fire("focusin", target);
  await turn();
  assert.deepEqual(asked.routes, [MATCH]);
  fire("focusout", target);
  assert.equal(reads[0].aborted, true);
  await turn();
  wait(100);
  await turn();
  assert.equal(reads.length, 1);
  fire("pointerover", target);
  wait(100);
  await turn();
  fire("pointerout", target);
  assert.equal(reads[1].aborted, true);
  await turn();
  fire("pointerover", target);
  fire("pointerdown", target, { pointerType: "mouse" });
  fire("pointerout", target);
  await turn();
  assert.equal(reads[2].aborted, false, "the pressed link still needs its read");
  fire("pointerover", link("/matchs?id=m_Ef34Gh"));
  for (const stop of undo.splice(0)) stop?.();
  assert.equal(reads[2].aborted, true);
  wait(500);
  await turn();
  assert.deepEqual(asked.routes, [MATCH], "no late hover after leaving the page");
  assert.equal(reads.length, 3);
});

test("a cancelled touch scroll keeps the press policy and the next link can take focus", async (t) => {
  const { fire, wait, asked } = await mount(t);
  const target = link(MATCH);
  for (const type of ["pointerover", "pointerdown", "pointercancel", "pointerout"])
    fire(type, target, { pointerType: "touch" });
  fire("focusin", target);
  wait(500);
  await new Promise((resolve) => setImmediate(resolve));
  assert.deepEqual(asked.routes, []);
  assert.deepEqual(asked.data, ["m_Ab12Cd"]);
  const other = link("/matchs?id=m_Ef34Gh");
  fire("focusin", other);
  assert.deepEqual(asked.routes, ["/matchs?id=m_Ef34Gh"]);
  fire("pointerdown", other, { pointerType: "touch" });
  fire("focusin", target);
  assert.deepEqual(asked.routes, ["/matchs?id=m_Ef34Gh", MATCH], "only the latest press suppresses focus");
});

test("data saving and slow connections suppress hover, press and focus prefetching", async (t) => {
  for (const connection of [{ saveData: true }, { effectiveType: "2g" }, { effectiveType: "slow-2g" }])
    await t.test(JSON.stringify(connection), async (t) => {
      const { fire, wait, asked } = await mount(t, { connection });
      for (const type of ["pointerover", "pointerdown", "focusin"]) fire(type, link(MATCH));
      wait(500);
      await new Promise((resolve) => setImmediate(resolve));
      assert.deepEqual(asked.routes, []);
      assert.deepEqual(asked.data, []);
    });
});

test("a finger that lands on a link reads its data, not its page; a mouse still reads both", async (t) => {
  const { asked, fire, wait } = await mount(t);
  const target = link(MATCH);
  fire("pointerover", target, { pointerType: "touch" });
  fire("pointerdown", target, { pointerType: "touch" });
  wait(1000);
  await new Promise((resolve) => setImmediate(resolve));
  assert.deepEqual(asked.routes, []);
  assert.deepEqual(asked.data, ["m_Ab12Cd"]);
  // The focus the tap leaves on the link is not a new intent.
  fire("focusin", target);
  assert.deepEqual(asked.routes, []);

  fire("pointerdown", link("/matchs?id=m_Ef34Gh"), { pointerType: "mouse" });
  fire("focusin", link("/matchs?id=m_Ij56Kl"));
  assert.deepEqual(asked.routes, ["/matchs?id=m_Ef34Gh", "/matchs?id=m_Ij56Kl"]);
  assert.deepEqual(asked.code, []);
  // A player's page no longer names his profile's code (joueurs/s/page.jsx): a mouse reads it with the page.
  fire("pointerdown", link("/joueurs?id=p_Ab12Cd"), { pointerType: "touch" });
  assert.deepEqual(asked.code, []);
  fire("pointerdown", link("/joueurs?id=p_Ab12Cd"), { pointerType: "mouse" });
  assert.deepEqual(asked.code, ["profile"]);
});

test("an opened match asks for its code right after the router's own request", async (t) => {
  // Also when nothing is read ahead: these files are needed now.
  const { asked, fire, wait } = await mount(t, { connection: { saveData: true, effectiveType: "2g" } });
  fire("click", link(MATCH));
  assert.deepEqual(asked.code, []);
  wait(0);
  assert.deepEqual(asked.code, ["opened results"]);
  fire("click", link("/matchs?id=m_Ab12Cd&tab=upcoming"));
  wait(0);
  assert.deepEqual(asked.code, ["opened results", "opened upcoming"]);
  // Another page, another site, a new tab: no match code.
  fire("click", link("/joueurs?id=p_Ab12Cd"));
  fire("click", link("https://elsewhere.example" + MATCH));
  fire("click", link(MATCH, { target: "_blank" }));
  fire("click", link(MATCH), { ctrlKey: true });
  wait(1000);
  assert.equal(asked.code.length, 2);
});

test("scrolling through the matches reads a match page's code once, when the scroll rests", async (t) => {
  const { asked, fire, wait, page } = await mount(t, { readyState: "interactive" });
  wait(60_000);
  assert.deepEqual(asked.code, [], "a visitor who never scrolls downloads nothing");
  fire("scroll");
  wait(2000);
  assert.deepEqual(asked.code, [], "never before the page has loaded");
  page.readyState = "complete";
  for (let i = 0; i < 10; i++) {
    fire("scroll");
    wait(200);
  }
  assert.deepEqual(asked.code, [], "never while the page is moving");
  fire("pointerdown", link("/joueurs?id=p_Ab12Cd"), { pointerType: "touch" });
  wait(2000);
  assert.deepEqual(asked.code, [], "never in front of the page a finger is opening");
  fire("scroll");
  wait(500);
  assert.deepEqual(asked.code, ["ahead match"]);
  await new Promise((resolve) => setImmediate(resolve));
  fire("scroll");
  wait(2000);
  assert.deepEqual(asked.code, ["ahead match"]);
});

test("a finger, a key or a new scroll stops the read ahead between its two steps; the next rest goes on with it", async (t) => {
  const { asked, ahead, fire, wait } = await mount(t);
  ahead.finished = false;
  const stops = {
    finger: () => fire("pointerdown", link("/joueurs?id=p_Ab12Cd"), { pointerType: "touch" }),
    // Enter on a link, or a screen reader's double tap: a click without a finger.
    key: () => fire("click", link("/joueurs?id=p_Ab12Cd")),
    scroll: () => fire("scroll"),
  };
  for (const [name, stop] of Object.entries(stops)) {
    fire("scroll");
    wait(300);
    assert.equal(ahead.calm(), true, name);
    stop();
    assert.equal(ahead.calm(), false, name);
    wait(300);
    await new Promise((resolve) => setImmediate(resolve));
  }
  const before = asked.code.length;
  ahead.finished = true;
  fire("scroll");
  wait(300);
  assert.equal(asked.code.length, before + 1);
});

test("the two steps: nothing once a finger is down, and the second only on a network that is not slow", async (t) => {
  let visits = 0,
    clock = 0,
    idle = Promise.resolve();
  t.mock.method(performance, "now", () => clock);
  globalThis.window = { requestIdleCallback: (run) => void idle.then(run) };
  t.after(() => delete globalThis.window);
  // What the first step says of the network is kept for the visit: each case is another visit.
  const visit = () => src(`services/page-code.js?visit=${++visits}`);
  const read = async (took, calm = () => true) => {
    const { readCodeAhead } = await visit();
    const asked = [];
    const step = (name) => async () => {
      asked.push(name);
      clock += took;
      if (took === 0) throw new Error("cut");
    };
    return [await readCodeAhead("match", calm, [step("page"), step("detail")]), asked];
  };
  assert.deepEqual(await read(400), [true, ["page", "detail"]]);
  // 3G on a phone whose browser does not say so (Safari, Firefox): 40 KB, not 200, and not asked again.
  assert.deepEqual(await read(1300), [true, ["page"]]);
  assert.deepEqual(await read(0), [true, ["page", "detail"]], "a lost file is the page's own affair");

  // 3G again, and a visitor who scrolls on while the first step arrives: the second rest knows the whole time it took.
  const tick = () => new Promise((resolve) => setImmediate(resolve));
  let arrive;
  const page = new Promise((resolve) => (arrive = resolve)),
    more = [];
  const { readCodeAhead } = await visit();
  const steps3G = [() => page, async () => more.push("detail")];
  const first = readCodeAhead("match", () => true, steps3G);
  await tick();
  clock += 700;
  const second = readCodeAhead("match", () => true, steps3G);
  await tick();
  clock += 600;
  arrive();
  assert.deepEqual(await Promise.all([first, second]), [true, true]);
  assert.equal(await readCodeAhead("match", () => true, steps3G), true);
  assert.deepEqual(more, []);
  // Nor is another kind of page read ahead in that visit.
  assert.equal(await readCodeAhead("player", () => true, [async () => more.push("player")]), true);
  assert.deepEqual(more, []);

  let down = false,
    steps = 0;
  assert.deepEqual(await read(400, () => steps++ === 0), [false, ["page"]]);
  // The phone is busy: the finger comes down before the browser has a moment for the read ahead.
  let free;
  idle = new Promise((resolve) => (free = resolve));
  const reading = read(400, () => !down);
  down = true;
  free();
  assert.deepEqual(await reading, [false, []]);
});

test("each list reads ahead the page it opens, once a visit", async (t) => {
  for (const [path, kind] of Object.entries({
    "/joueurs": "player",
    "/joueurs?playersView=finds": "player",
    "/classement-joueurs": "player",
    "/clubs": "club",
    "/power-ranking": "club",
  }))
    await t.test(path, async (t) => {
      const { asked, fire, wait } = await mount(t, { address: `https://vega.example${path}` });
      for (let i = 0; i < 3; i++) {
        fire("scroll");
        wait(300);
        await new Promise((resolve) => setImmediate(resolve));
      }
      assert.deepEqual(asked.code, [`ahead ${kind}`]);
    });
});

test("the router brings a new page to its top: that is no scroll of the visitor's", async (t) => {
  const { asked, fire, wait, page } = await mount(t, { address: "https://vega.example/joueurs" });
  page.scrollY = 0;
  fire("scroll");
  wait(5000);
  assert.deepEqual(asked.code, []);
  // The visitor goes down and back up: that is one, and it ends at the top.
  page.scrollY = 300;
  fire("scroll");
  page.scrollY = 0;
  fire("scroll");
  wait(300);
  assert.deepEqual(asked.code, ["ahead player"]);
});

test("a page opened after a scroll is brought to its top by the router, also at the same path", async (t) => {
  const { asked, fire, wait, page } = await mount(t, { address: "https://vega.example/clubs?view=ranking" });
  fire("scroll");
  globalThis.location = new URL("https://vega.example/clubs");
  page.scrollY = 0;
  fire("scroll");
  wait(5000);
  assert.deepEqual(asked.code, []);
});

test("elsewhere, six links of one kind on the screen are a list: a squad, a league's matches", async (t) => {
  const at = (href, top, width = 200) => ({
    getAttribute: () => href,
    getBoundingClientRect: () => ({ width, top, bottom: top + 40 }),
  });
  const players = (count, top, width) => Array.from({ length: count }, (_, i) => at(`/joueurs?season=x&id=p_Ab12C${i}`, top + i * 50, width));
  const club = "https://vega.example/clubs?id=t_Ab12Cd";
  const matches = Array.from({ length: 5 }, (_, i) => at(`/matchs?id=m_Ab12C${i}&tab=results`, 500 + i * 40));
  for (const [name, links, expected] of [
    ["a squad", [...matches, ...players(8, 100)], ["ahead player"]],
    ["the last five matches", [...matches, at("/clubs?id=t_Ab12Cd", 100), at("/wiki?id=x", 100)], []],
    ["a squad below the screen", players(8, 845), []],
    ["a squad in a closed panel", players(8, 100, 0), []],
  ])
    await t.test(name, async (t) => {
      const { asked, fire, wait } = await mount(t, { address: club, links });
      fire("scroll");
      wait(300);
      assert.deepEqual(asked.code, expected);
    });
});

test("a player or a club being opened: its code and its reads start at the tap, and the last tap wins", async (t) => {
  // Also when data is saved: these files are needed now.
  const { asked, fire, wait } = await mount(t, { address: "https://vega.example/joueurs", connection: { saveData: true } });
  fire("click", link("/joueurs?id=p_Ab12Cd"));
  assert.deepEqual(asked.actors, [], "after the router's own request");
  wait(0);
  fire("click", link("/joueurs?id=p_Ef34Gh&playerView=games"));
  wait(0);
  fire("click", link("/clubs?id=t_Ij56Kl"));
  wait(0);
  assert.deepEqual(asked.actors, [
    "player p_Ab12Cd",
    "let p_Ab12Cd go",
    "player p_Ef34Gh, another tab",
    "let p_Ef34Gh go",
    "club t_Ij56Kl",
  ]);
  fire("click", link("/clubs"));
  assert.equal(asked.actors.pop(), "let t_Ij56Kl go");
  fire("click", link("/joueurs?id=p_Ab12Cd"), { ctrlKey: true });
  wait(1000);
  assert.equal(asked.actors.length, 5);
});

test("only the latest click can start an opening read before the deferred task runs", async (t) => {
  const { asked, fire, wait, undo } = await mount(t, { address: "https://vega.example/joueurs" });
  fire("click", link("/joueurs?id=p_Ab12Cd"));
  fire("click", link("/clubs?id=t_Ij56Kl"));
  wait(0);
  assert.deepEqual(asked.actors, ["club t_Ij56Kl"]);
  fire("click", link("/joueurs?id=p_Ef34Gh"));
  fire("click", link("/joueurs"));
  wait(0);
  assert.deepEqual(asked.actors, ["club t_Ij56Kl", "let t_Ij56Kl go"]);
  fire("click", link("/joueurs?id=p_Ef34Gh"));
  for (const stop of undo.splice(0)) stop?.();
  wait(0);
  assert.equal(asked.actors.length, 2);
});

test("a player being opened: his page's reads, each once; none for another tab, nor once he is left", async (t) => {
  const { readOpenedActor } = await src("services/page-code.js?opened");
  const asked = [];
  t.mock.method(globalThis, "fetch", async (url) => {
    asked.push(new URL(url, HOME).pathname);
    return Response.json({ data: { leagues: [], clubs: [] }, routes: {}, clubRoutes: {} });
  });
  const rest = async () => {
    for (let i = 0; i < 50; i++) await new Promise((resolve) => setTimeout(resolve, 5));
  };
  const intent = (id) => ({ kind: "player", params: { player: id, season: "2026/2027" }, manifest: MANIFEST });
  readOpenedActor(intent("p_Ab12Cd"), false);
  await rest();
  assert.deepEqual(asked, []);
  const letGo = readOpenedActor(intent("p_Ab12Cd"), true);
  await rest();
  letGo();
  assert.equal(new Set(asked).size, asked.length, asked.join());
  assert.ok(asked.includes("/api/players/p_Ab12Cd") || asked.includes("/api/pitchapi/players/p_Ab12Cd"), asked.join());
  asked.length = 0;
  // Another page opened at once: nothing is asked for the first.
  readOpenedActor(intent("p_Ef34Gh"), true)();
  await rest();
  assert.deepEqual(asked, []);
});

test("nothing is read ahead away from a list, on a slow network or when data is saved", async (t) => {
  for (const options of [
    { address: "https://vega.example/nations" },
    { connection: { saveData: true, effectiveType: "4g" } },
    { connection: { effectiveType: "3g" } },
    { connection: { effectiveType: "slow-2g" } },
  ])
    await t.test(JSON.stringify(options), async (t) => {
      const { asked, fire, wait } = await mount(t, options);
      fire("scroll");
      wait(5000);
      assert.deepEqual(asked.code, []);
    });
});

test("Safari has neither navigator.connection nor requestIdleCallback: the calendar still reads ahead", async (t) => {
  const { asked, fire, wait, listeners, undo } = await mount(t, { address: "https://vega.example/matchs", idle: false });
  fire("scroll");
  wait(251);
  assert.deepEqual(asked.code, ["ahead match"]);
  for (const stop of undo.splice(0)) stop?.();
  assert.deepEqual(Object.values(listeners).map((set) => set.size).filter(Boolean), []);
});

test("the code of a match, a player and a club has one loader, so the read ahead and the page share their files", async () => {
  const folder = path.join(root, "dashboard/frontend/src");
  const found = [];
  for (const file of await fs.readdir(folder, { recursive: true })) {
    if (!/\.jsx?$/.test(file)) continue;
    const source = await fs.readFile(path.join(folder, file), "utf8");
    if (/import\("[^"]*\/(MatchesPage|MatchDetail|MatchPreviewHeld|PlayersPage|PlayerSeasonProfile|ClubsPage|ClubScoutProfile)\.jsx"\)/.test(source)) found.push(file);
  }
  assert.deepEqual(found, ["services/page-code.js"]);
  // The in-app shell of a player leaves the profile to that loader: named by the shell too, 24 KB of it came twice.
  const shell = await fs.readFile(path.join(root, "dashboard/frontend/app/(locale)/loc/[lang]/joueurs/s/page.jsx"), "utf8");
  assert.doesNotMatch(shell, /PlayerPage|PlayerSeasonProfile/);
  assert.match(await fs.readFile(path.join(folder, "shared-modules.js"), "utf8"), /"\.\/services\/page-code\.js"/);
});

for (const [query, expected, saveData = false] of [
  ["", "club"], ["?tab=players", "player"], ["?role=goalkeeper", "player"],
  ["?role=goalkeeper&tab=unknown", "player"], ["?tab=clubs&role=goalkeeper", "club"],
  ["?tab=nations", null], ["?tab=nations&role=goalkeeper", null],
  ["?tab=players", null, true],
]) {
  test("a quiet scroll warms only the ranking's destination " + query + " saving=" + saveData, async (t) => {
    const address = new URL("/power-ranking/" + query, HOME).href;
    const target = expected === "player" ? "/joueurs/?id=p_" : expected === "club" ? "/clubs/?id=t_" : "/nations/?id=t_";
    const links = Array.from({ length: 8 }, (_, i) => ({
      getAttribute: () => target + String(i).padStart(6, "0"),
      getBoundingClientRect: () => ({ width: 120, top: i * 44, bottom: i * 44 + 40 }),
    }));
    const { asked, fire, wait } = await mount(t, { address, links, connection: { saveData, effectiveType: "4g" } });
    fire("scroll");
    wait(300);
    assert.deepEqual(asked.code, expected ? ["ahead " + expected] : []);
  });
}
