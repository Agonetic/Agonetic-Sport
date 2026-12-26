/**
 * A tap made before the page's code runs. The server draws the page seconds before its code is there: until then a
 * button has nobody behind it, and React keeps no click for later. The last such tap is kept here and handed to its
 * button once React has it, so that the visitor gets what was asked, once. Failure modes: ET-1 to ET-11,
 * docs/audits/2026-12-26/FAILURE_MODES_EARLY_TAPS.md.
 *
 * In the page's head, before all code. Only a button that shows a state is kept for (a tab, an option, a picker, a fold,
 * a row to choose): its state tells whether the tap is still to be done. Links are the browser's own; a form's
 * button and a favourite are never replayed. When in doubt the tap is lost, as it was before.
 */
export const KEPT_MS = 10_000;
export const EARLY = ["selected", "pressed", "expanded", "haspopup"].map(
  (state) => `button[aria-${state}]`,
);
export const NEVER = "dialog,.research-bookmark,[data-no-early-tap]";

/* Runs alone in the page: nothing else of this module is within its reach. */
function keep(early, never, keptMs) {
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
  const state = (button) =>
    ["selected", "pressed", "expanded"]
      .map((name) => button.getAttribute(`aria-${name}`))
      .join();
  // Without what is not read aloud: a picture that fails becomes initials.
  const words = (node) =>
    node.nodeType === 3
      ? node.data
      : node.getAttribute?.("aria-hidden") === "true"
        ? ""
        : [...node.childNodes].map(words).join("");
  // « Season : 2026/2027 » is the season's picker, whatever the season, and « Live (5) » the live filter, whatever the
  // number. The group tells two « Total » apart.
  const name = (button) =>
    [
      (button.getAttribute("aria-label") || words(button)).split(
        / : | \(\d+\)$/,
      )[0],
      button.closest("[role=group],[role=tablist]")?.getAttribute("aria-label"),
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
  const alone = () => {
    const same = [...document.querySelectorAll(early)].filter(
      (button) =>
        name(button) === tap.name && button.getBoundingClientRect().width > 0,
    );
    return same.length === 1 && same[0];
  };
  /* The button tapped, or the one that took its place, a part of the page drawn anew at the start: only if no other
     had that name, before or after. */
  const find = () => {
    if (!tap.button.isConnected) return tap.alone && alone();
    if (tap.alone === undefined) tap.alone = Boolean(alone());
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
      const button = event.target.closest?.(early);
      // A form's button, even outside it: the browser sends the form without waiting for the code.
      if (!button || button.form || button.closest(never)) return;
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
      if (!taken(button)) tap.alone = Boolean(alone());
      button.addEventListener("click", () => taken(button) && drop(), {
        capture: true,
        once: true,
      });
      timer = setTimeout(answer, tap.pause);
    },
    true,
  );
  // The visitor went on to something else, or left: a page may come back whole with the back button.
  addEventListener("keydown", (event) => event.isTrusted && drop(), true);
  addEventListener("popstate", drop);
  addEventListener("pagehide", drop);
}

export const earlyTapScript = `(${keep})(${JSON.stringify(EARLY.join())},${JSON.stringify(NEVER)},${KEPT_MS})`;
