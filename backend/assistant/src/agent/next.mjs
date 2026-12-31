/**
 * The questions an answer proposes to go on with. The model writes them in a block at its end (prompt.mjs, RULES); they
 * are taken out of the text as it streams, for the page to show as buttons. Failure modes: FAILURE_MODES.md, section 3.
 */
const OPEN = "<suites>";
const CLOSE = "</suites>";
/** Questions shown, and the characters of the longest. */
const NEXT_MAX = 3;
const LONGEST = 120;

/** Where the block may be about to begin: the end of what is held, with the blank before it. */
const BEGUN = new RegExp(`\\s*(?:${[...OPEN].map((_, i) => OPEN.slice(0, i + 1)).reverse().join("|")})?$`);
/** The words alone: no bullet, no bold, no link. */
const wordsOf = (line) => line.replace(/^\s*(?:[-*•]|\d+[.)])\s+/, "").replace(/\[([^\]]*)\]\([^)]*\)/g, "$1").replaceAll("**", "").trim();

export function createNext() {
  let held = "",
    inside = null, // The block's text; null before it.
    isClosed = false;

  return {
    /** What of the text is the answer's, and can go on. */
    push(text) {
      held += text;
      let out = "";
      if (inside === null) {
        const at = held.indexOf(OPEN);
        if (at < 0) {
          const from = BEGUN.exec(held).index;
          out = held.slice(0, from);
          held = held.slice(from);
          return out;
        }
        out = held.slice(0, at).trimEnd();
        held = held.slice(at + OPEN.length);
        inside = "";
      }
      if (isClosed) {
        out += held;
        held = "";
        return out;
      }
      const at = held.indexOf(CLOSE);
      if (at < 0) return out;
      inside = held.slice(0, at);
      isClosed = true;
      out += held.slice(at + CLOSE.length);
      held = "";
      return out;
    },
    /** What was still held at the end of a turn. */
    end() {
      const rest = inside === null || isClosed ? held : "";
      // Cut in the middle of the block: its last line may be half a question.
      if (inside !== null && !isClosed) inside = held.slice(0, held.lastIndexOf("\n") + 1);
      held = "";
      return rest;
    },
    /** The turn's text was taken back. */
    drop() {
      held = "";
      inside = null;
      isClosed = false;
    },
    get questions() {
      const lines = (inside ?? "").split("\n").map(wordsOf).filter((line) => line && line.length <= LONGEST);
      return [...new Set(lines)].slice(0, NEXT_MAX);
    },
  };
}
