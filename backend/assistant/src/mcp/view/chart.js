// The page of a chart, inside the conversation: the site's own (components/AssistantChart.jsx) without React, in a frame that
// reaches nothing but the application around it, by messages (MCP Apps, 2026-01-26). build.mjs puts before it the texts
// (TEXTS) and the functions of services/assistant-chart.js. Every text goes in as text, never as HTML.

/** The lines drawn at first: an application wants a short card. */
const FIRST = 5;
const CHART = "agonetic/chart";
const root = document.documentElement;

function make(tag, given = {}, ...children) {
  const node = document.createElement(tag);
  for (const [key, value] of Object.entries(given)) {
    if (key.startsWith("on")) node.addEventListener(key.slice(2), value);
    else if (value !== undefined && value !== null && value !== false) node.setAttribute(key, value === true ? "" : value);
  }
  node.append(...children.filter((child) => child !== null && child !== undefined && child !== false));
  return node;
}

// The messages with the application.
const asked = new Map();
const send = (message) => parent.postMessage({ jsonrpc: "2.0", ...message }, "*");
const ask = (method, params) =>
  new Promise((resolve, reject) => {
    const id = asked.size + 1;
    asked.set(id, { resolve, reject });
    send({ id, method, params });
  });
const context = {};
let chart = null;
let isOver = false;

function dress({ theme, styles, locale }) {
  if (theme) root.dataset.theme = theme;
  for (const [name, value] of Object.entries(styles?.variables ?? {})) if (value && name.startsWith("--")) root.style.setProperty(name, value);
  if (styles?.css?.fonts && !document.getElementById("fonts")) document.head.append(make("style", { id: "fonts" }, styles.css.fonts));
  if (locale && locale !== context.locale) {
    context.locale = locale;
    if (chart) show();
  }
}

addEventListener("message", ({ source, data }) => {
  if (source !== parent || data?.jsonrpc !== "2.0") return;
  const { id, method, params } = data;
  if (!method) {
    const waiting = asked.get(id);
    if (data.error) waiting?.reject(data.error);
    else waiting?.resolve(data.result);
  } else if (id !== undefined) {
    if (method === "ping" || method === "ui/resource-teardown") send({ id, result: {} });
    else send({ id, error: { code: -32601, message: "Method not found" } });
  } else if (method === "ui/notifications/host-context-changed") dress(params ?? {});
  else if (method === "ui/notifications/tool-result" || method === "ui/notifications/tool-cancelled") {
    chart = params?._meta?.[CHART] ?? null;
    isOver = true;
    show();
  }
});

/** The page's height is its content's: none when the read had nothing to draw. */
let height = -1;
new ResizeObserver(() => {
  const now = Math.ceil(root.getBoundingClientRect().height);
  if (now !== height) send({ method: "ui/notifications/size-changed", params: { height: (height = now) } });
}).observe(root);

function show() {
  const wait = !isOver && make("div", { class: "wait" }, make("i"), make("i"), make("i"));
  document.body.replaceChildren(...[wait || (chart && figureOf(chart))].filter(Boolean));
}

function figureOf(given) {
  const asIs = context.locale ?? navigator.language;
  const lang = asIs.slice(0, 2).toLowerCase();
  const copy = TEXTS[lang] ?? TEXTS.en;
  const locale = TEXTS[lang] ? asIs : "en-GB";
  root.lang = TEXTS[lang] ? lang : "en";
  const { rows, scope } = given;
  const measures = measuresOf(given);
  const range = minutesOf(given);
  const ranked = measures.filter((one) => one.isRanked);
  const isOneStat = measures.every((one) => one.key === measures[0].key);
  // The site puts a comparison in a table (components/AssistantComparison.jsx); here, one criterion at a time.
  const isCompared = isComparison(given);
  const compared = given.kind === "club" ? copy.comparison.clubs : copy.comparison;
  const state = { measure: ranked[0], minutes: range?.min ?? 0, shown: FIRST };

  const whole = new Intl.NumberFormat(locale);
  const say = (text, values) => text.replace(/\{(\w+)\}/g, (_, key) => values[key]);
  const labelOf = ({ key }) => copy.measures[key] ?? key;
  const baseOf = ({ base }) => copy.bases[base];
  const textOf = (one, value) => {
    const digits = digitsOf(rows, one);
    const isShare = one.unit === "percent";
    return new Intl.NumberFormat(locale, { style: isShare ? "percent" : "decimal", minimumFractionDigits: digits, maximumFractionDigits: digits }).format(isShare ? value / 100 : value);
  };
  const day = (date) => new Intl.DateTimeFormat(locale, { dateStyle: "long", timeZone: "UTC" }).format(new Date(date));
  const joined = (parts) => parts.filter(Boolean).join(" · ");
  const played = () => say(copy.minutes, { count: whole.format(state.minutes) });
  const matches = new Intl.PluralRules(locale);
  const figureOf = (one, row) => shiftOf(one, row, (value) => textOf(one, value));
  /** Its place among the players of the position, or the clubs: null for a figure that has none. */
  const placeOf = (row) => row.ranks?.[given.measures.findIndex(({ key }) => key === state.measure.key)];
  /** The figures of a line that its bar does not say. */
  const othersOf = (row) => [
    placeOf(row) != null && say(compared.better, { share: new Intl.NumberFormat(locale, { style: "percent" }).format(placeOf(row) / 100) }),
    row.matches != null && say(copy.match[matches.select(row.matches)] ?? copy.match.other, { count: whole.format(row.matches) }),
    row.minutes != null && say(copy.played, { count: whole.format(row.minutes) }),
    ...measures.filter((one) => one !== state.measure && one.valueOf(row) != null).map((one) => `${isOneStat ? baseOf(one) : labelOf(one)} : ${figureOf(one, row)}`),
  ];

  const [first] = measures;
  /** A statistic and what it is counted by. */
  const headOf = (one) => joined([labelOf(one), one.base && one.base !== "total" && baseOf(one)]);
  const titleOf = () => (isCompared || (isOneStat && ranked.length < 2) ? headOf(state.measure) : isOneStat ? labelOf(first) : scope[0]);
  const title = make("strong", {}, titleOf());
  const under = joined([copy.roles[given.position], given.isEurope && copy.europe, ...(isOneStat || isCompared ? scope : scope.slice(1)), !range && given.minutes > 0 && say(copy.minutes, { count: whole.format(given.minutes) }), rows.some((row) => row.before) && copy.shift, given.round && copy.rounds[given.round], given.from && say(copy.since, { date: day(given.from) }), given.to && say(copy.until, { date: day(given.to) }), "Agonetic Sport"]);

  const list = make("ol");
  const more = make("button", { type: "button", onclick: () => ((state.shown += 10), draw()) }, copy.more);
  const open = (line) => {
    for (const one of list.children) one.toggleAttribute("data-on", one === line);
    list.toggleAttribute("data-open", Boolean(line));
  };
  /** The site's page, in the person's browser: the application opens it, a frame may not. */
  const visit = (event, url) => {
    event.preventDefault();
    ask("ui/open-link", { url }).catch(() => {});
  };
  const nameOf = (row) => (row.isAverage ? copy.comparison.clubs.average : row.name);
  const aboutOf = (row) => joined([row.isReference && copy.comparison.reference, row.team]);
  const lineOf = ({ row, value, was }, highest) => {
    const others = othersOf(row).filter(Boolean);
    const line = make(
      "li",
      {
        onpointerenter: (event) => event.pointerType === "mouse" && open(line),
        onpointerleave: (event) => event.pointerType === "mouse" && open(null),
        onclick: (event) => event.pointerType !== "mouse" && event.detail > 0 && open(line.hasAttribute("data-on") ? null : line),
        onfocusin: (event) => event.target.matches(":focus-visible") && open(line),
        onfocusout: () => open(null),
      },
      make("span", { class: "name" }, /^https:/.test(row.page ?? "") ? make("a", { href: row.page, onclick: (event) => visit(event, row.page) }, nameOf(row)) : nameOf(row), aboutOf(row) && make("small", {}, aboutOf(row))),
      make("span", { class: "bar", "data-was": Number.isFinite(was), style: `--share: ${value / highest}; --was: ${(was ?? 0) / highest}` }, make("b", {}, figureOf(state.measure, row))),
      others.length > 0 && make("span", { class: "more" }, others.join(" · ")),
    );
    return line;
  };
  function draw() {
    const lines = linesOf(rows, state.measure, state.minutes);
    title.textContent = titleOf();
    list.replaceChildren(...lines.slice(0, state.shown).map((line) => lineOf(line, highestOf(lines))));
    list.removeAttribute("data-open");
    more.hidden = lines.length <= state.shown;
  }

  const choices = ranked.map((one) =>
    make("button", { type: "button", "aria-pressed": String(one === state.measure), onclick: () => {
      state.measure = one;
      choices.forEach((choice, index) => choice.setAttribute("aria-pressed", String(ranked[index] === one)));
      draw();
    } }, isOneStat ? baseOf(one) : labelOf(one)),
  );
  const least = make("span", {}, played());
  const slider = range && make("label", {}, make("input", { type: "range", ...range, value: range.min, oninput: (event) => {
    state.minutes = Number(event.target.value);
    least.textContent = played();
    draw();
  } }), least);
  draw();
  return make("figure", { "aria-labelledby": "said" }, make("figcaption", { id: "said" }, title, under), (choices.length > 1 || slider) && make("div", { class: "controls" }, choices.length > 1 && make("div", { class: "measures" }, ...choices), slider), list, more);
}

show();
ask("ui/initialize", { protocolVersion: "2026-01-26", appInfo: { name: "Agonetic Sport", version: "1.0.0" }, appCapabilities: {} })
  .then(({ hostContext }) => {
    dress(hostContext ?? {});
    send({ method: "ui/notifications/initialized" });
  })
  .catch(() => {});
