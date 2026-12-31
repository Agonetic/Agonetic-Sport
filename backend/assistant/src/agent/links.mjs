/**
 * The links of an answer, as it is written: only pages the tools named, or whose identifier they gave. A model that
 * makes up an address loses the link and keeps its words, so a reader never lands on a page that is not there. The
 * names it leaves without a link are given theirs (names.mjs).
 */
import { createNames, ID, PATHS } from "./names.mjs";

const OFFERS = "/offres";
const LINK = /^\[([^[\]\n]*)\]\(([^()\s]*)\)/;
const LINK_BEGUN = /^\[[^[\]\n]*(?:\](?:\([^()\s]*)?)?$/;
/** A link longer than this is not one: its text is no longer held back. */
const HELD_MAX = 400;

/** `earlier`: the answers already given in this conversation, whose links may be used again. `names`: createNames, once per question. */
export function createLinks(earlier = [], names = createNames()) {
  const known = new Set([OFFERS]);
  let held = "";
  let cut = 0;
  for (const answer of earlier) for (const [, address] of answer.matchAll(/\]\((\/[^/\\()\s][^()\s]*)\)/g)) known.add(address);

  const isKnown = (address) => {
    if (known.has(address) || names.opens(address)) return true;
    const [path, id] = address.split("?id=");
    return Boolean(id) && known.has(id) && PATHS[ID.exec(id)?.[1]] === path;
  };
  /** What can be shown of what is held; `isOver`: nothing more is coming, a link cut short leaves its words. */
  function release(isOver) {
    let out = "";
    while (held) {
      const at = held.indexOf("[");
      out += names.push(at < 0 ? held : held.slice(0, at));
      held = at < 0 ? "" : held.slice(at);
      if (!held) break;
      const whole = LINK.exec(held);
      if (whole) {
        const isKept = isKnown(whole[2]);
        if (!isKept) cut += 1;
        if (isKept) {
          out += names.flush() + whole[0];
          names.pass(whole[1], whole[2]);
        } else out += names.push(whole[1]);
        held = held.slice(whole[0].length);
      } else if (!isOver && held.length < HELD_MAX && LINK_BEGUN.test(held)) break;
      else if (isOver && LINK_BEGUN.test(held) && held.includes("](")) {
        out += names.push(held.slice(1, held.indexOf("](")));
        held = "";
      } else {
        out += names.push("[");
        held = held.slice(1);
      }
    }
    return isOver ? out + names.flush() : out;
  }

  return {
    /** Every identifier and page of a tool's result can be linked to from now on. */
    learn(value) {
      if (typeof value === "string") {
        if (ID.test(value) || value.startsWith("/")) known.add(value);
      } else if (value !== null && typeof value === "object") for (const inner of Object.values(value)) this.learn(inner);
    },
    push(text) {
      held += text;
      return release(false);
    },
    /** What was still held at the end of a turn. */
    end: () => release(true),
    /** The turn's text was taken back. */
    drop() {
      held = "";
      names.drop();
    },
    get cut() {
      return cut;
    },
  };
}
