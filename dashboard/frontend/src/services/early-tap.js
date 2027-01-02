/**
 * What a visitor does before the page's code runs. The server draws the page seconds before its code is there: until
 * then a button has nobody behind it, and React keeps no click for later. The last such tap is kept here and handed to
 * its button once React has it, so that the visitor gets what was asked, once. Letters typed in a field meanwhile are
 * told to React when it takes the field over: it would erase them. Failure modes: ET-1 to ET-11,
 * docs/audits/2026-12-26/FAILURE_MODES_EARLY_TAPS.md; EI-1 to EI-8, FAILURE_MODES_EARLY_INPUT.md beside it.
 *
 * In the page's head, before all code. A button's state, or what is written around it when it shows none (next page, a
 * column to sort), tells whether the tap is still to be done. Links are the browser's own; a form's button, a favourite
 * and what `data-no-early-tap` marks (what pays, signs out, writes or copies) are never replayed. When in doubt the tap
 * is lost, as it was before.
 */
export const KEPT_MS = 10_000;
export const NEVER = "dialog,.research-bookmark,[data-no-early-tap]";
/* Pages where one pays, signs in or out, lets an application in, or sends a statement: there a button that shows no state may do just that. */
export const CLOSED =
  "/(offres|compte|connexion|retractation|rapport|agon|autoriser)(/|$)";
export const FIELDS = ["text", "search", "email"]
  .map((type) => `input[type=${type}]`)
  .join();

/* Runs alone in the page: nothing else of this module is within its reach. */
function keep(never, closed, fields, keptMs) {
  let tap = null,
    timer = 0,
    seen = null;
  const drop = () => {
    tap = null;
    clearTimeout(timer);
  };
  // React leaves its props on a tag once it has drawn it or taken it over from the server.
  const taken = (button) =>
    Object.keys(button).some((key) => key.startsWith("__reactProps$"));
  // Without what is not read aloud: a picture that fails becomes initials.
  const words = (node) =>
    node.nodeType === 3
      ? node.data
      : node.getAttribute?.("aria-hidden") === "true"
        ? ""
        : [...node.childNodes].map(words).join("");
  const shown = (button) =>
    ["selected", "pressed", "expanded", "haspopup"]
      .map((name) => button.getAttribute(`aria-${name}`))
      .join("");
  // Without a state, what is written around it; not the numbers: « 1–12 / 200 » beside « Next » becomes « 1–13 / 200 »
  // on a taller window.
  const state = (button) =>
    shown(button) || words(button.parentNode).replace(/\d+/g, "");
  // « Season : 2026/2027 » is the season's picker, whatever the season, and « Live (5) » the live filter, whatever the
  // number. The group tells two « Total » apart.
  const name = (button) =>
    [
      (button.getAttribute("aria-label") || words(button)).split(
        / : | \(\d+\)$/,
      )[0],
      button
        .closest("[role=group],[role=tablist],nav")
        ?.getAttribute("aria-label"),
    ].join("|");
  // The page, whatever else its address says: a link may have led to another one meanwhile.
  const place = () =>
    location.pathname.replace(/\/$/, "") +
    new URLSearchParams(location.search).get("id");
  // A bar of tabs may stay in sight, stuck to the top, while its page is read far below.
  const inSight = (button) => {
    const { width, top, bottom } = button.getBoundingClientRect();
    return (
      width > 0 &&
      bottom > 0 &&
      top < innerHeight &&
      Math.abs(scrollY - tap.scroll) < innerHeight / 4
    );
  };
  const alone = (list, called) => {
    const same = [...document.querySelectorAll(list)].filter(
      (one) => name(one) === called && one.getBoundingClientRect().width > 0,
    );
    return same.length === 1 && same[0];
  };
  /* The button tapped, or the one that took its place, a part of the page drawn anew at the start: only if no other
     had that name, before or after. */
  const find = () => {
    if (!tap.button.isConnected) return tap.alone && alone("button", tap.name);
    if (tap.alone === undefined) tap.alone = Boolean(alone("button", tap.name));
    return name(tap.button) === tap.name && tap.button;
  };
  const answer = () => {
    if (performance.now() > tap.until || place() !== tap.place) return drop();
    const button = find();
    if (button && taken(button)) {
      // Done meanwhile, scrolled away, or under a window that opened.
      if (
        state(button) !== tap.state ||
        !inSight(button) ||
        document.querySelector("dialog[open]")
      )
        return drop();
      // React stops a click on its way down when the part it falls on is not ready: then it never comes to the button.
      button.addEventListener("click", drop, { capture: true, once: true });
      const { event } = tap;
      button.dispatchEvent(new event.constructor("click", event));
      if (!tap) {
        // The answer is seen at the next picture, and it takes a moment to hold one's finger back.
        const shown = (seen = { event, at: Infinity });
        requestAnimationFrame(() =>
          setTimeout(() => (shown.at = performance.now() + 250)),
        );
        return;
      }
      tap.pause *= 2;
    }
    timer = setTimeout(answer, tap.pause);
  };

  addEventListener(
    "click",
    (event) => {
      if (!event.isTrusted) return;
      // An impatient visitor's next tap, made before the answer was seen: it would undo it, or fall on what it opened.
      if (
        seen &&
        event.detail &&
        event.timeStamp < seen.at &&
        Math.abs(event.clientX - seen.event.clientX) < 24 &&
        Math.abs(event.clientY - seen.event.clientY) < 24
      ) {
        event.stopImmediatePropagation();
        return event.preventDefault();
      }
      seen = null;
      drop();
      const button = event.target.closest?.("button");
      // A form's button, even outside it: the browser sends the form without waiting for the code.
      if (!button || button.form || button.closest(never)) return;
      if (!shown(button) && location.pathname.match(closed)) return;
      tap = {
        event,
        button,
        name: name(button),
        place: place(),
        scroll: scrollY,
        state: state(button),
        until: performance.now() + keptMs,
        pause: 50,
      };
      if (!taken(button)) tap.alone = Boolean(alone("button", tap.name));
      button.addEventListener("click", () => taken(button) && drop(), {
        capture: true,
        once: true,
      });
      timer = setTimeout(answer, tap.pause);
    },
    true,
  );
  /* Letters typed before the code. React takes a field over with its letters, then writes its own idea of it over them:
     what the server drew. That writing is held off (nothing is written here either: a keyboard may be in the middle of a
     word), and React is told of the letters as of one typed now. */
  const typed = new Map();
  let looks = 0,
    next = 0;
  const proto = HTMLInputElement.prototype;
  const real = Object.getOwnPropertyDescriptor(proto, "value");
  const hold = {
    ...real,
    set(value) {
      if (typed.has(this) && value === this.defaultValue) return soon();
      // The page has something else to show in it.
      typed.delete(this);
      real.set.call(this, value);
    },
  };
  const soon = () => {
    clearTimeout(next);
    next = setTimeout(tell, 50);
  };
  const tell = () => {
    for (const [first, kept] of typed) {
      const field = first.isConnected
        ? first
        : kept.alone && alone(fields, kept.name);
      if (!field || !taken(field)) continue;
      // A list opens under such a field: not under the eyes of a visitor who went on to something else.
      const gone =
        place() !== kept.place ||
        (field.getAttribute("role") === "combobox" &&
          document.activeElement !== field);
      if (gone || (field !== first && field.value !== field.defaultValue)) {
        typed.delete(first);
        if (field === first) field.value = field.defaultValue;
        continue;
      }
      // React hears a field only when its value is not the last one it knows of: that one is the server's from here.
      if (field === first) field.value = field.defaultValue;
      else real.set.call(field, kept.text);
      field.addEventListener("input", () => typed.delete(first), {
        capture: true,
        once: true,
      });
      field.dispatchEvent(new InputEvent("input", { bubbles: true }));
    }
    if (!typed.size) {
      clearTimeout(next);
      Object.defineProperty(proto, "value", real);
    } else if (++looks < keptMs / 50) soon();
  };
  addEventListener(
    "input",
    (event) => {
      if (!event.isTrusted) return;
      drop();
      const field = event.target;
      if (!field.matches?.(fields) || field.closest(never)) return;
      if (taken(field) && !typed.has(field)) return;
      typed.set(field, {
        name: name(field),
        text: field.value,
        place: place(),
        alone: alone(fields, name(field)),
      });
      if (field.value === field.defaultValue) typed.delete(field);
      Object.defineProperty(proto, "value", hold);
      looks = 0;
      soon();
    },
    true,
  );
  // The visitor went on to something else, or left: a page may come back whole with the back button.
  addEventListener("keydown", (event) => event.isTrusted && drop(), true);
  addEventListener("popstate", drop);
  addEventListener("pagehide", drop);
}

export const earlyTapScript = `(${keep})(${JSON.stringify(NEVER)},${JSON.stringify(CLOSED)},${JSON.stringify(FIELDS)},${KEPT_MS})`;
