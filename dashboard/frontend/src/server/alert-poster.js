/**
 * The picture of an alert's e-mail: the player in the dots of our symbol, behind the columns of the ten last matches, the
 * club's colour on those that count. Each dot keeps the photo's own colour, on paper: in one ink, or on the night, a face
 * with a dark skin turned white or could not be read (31 December 2026).
 */
import {
  COLUMNS,
  POSTER_ROWS,
  posterKind,
} from "../../../shared/alert-poster.js";
import { crestColours } from "../services/crest-colours.js";

export const COLS = 100;
/** A dot's square, in pixels: the picture is shown at half its size. */
const CELL = 12;
const PAPER = [242, 241, 237];
const IDLE = [207, 206, 200];
const GREY = [169, 168, 162];
const INK = [18, 21, 23];
/** Of the grid: the player's side, left and top; the rows of a column of 100. */
const FACE = { side: 70, left: 16, top: 3 };
const TALLEST = { both: 40, bars: 58 };
/** The highest column in front of a face stays under the mouth: five whole matches in a row hid it. */
const UNDER_THE_MOUTH = 32;
const SMALL = 0.13;

/** The contrast with the paper under which columns and a large figure are hard to read (WCAG 1.4.11). */
const CONTRAST_MIN = 3;
/** Darkened until it can be read, a yellow turns to mud: the crest's next colour is taken, or the ink. */
const YELLOW = { from: 38, to: 72 };

function rgbOfHsl(h, s, l) {
  const a = s * Math.min(l, 1 - l);
  return [0, 8, 4].map((n) => {
    const k = (n + h / 30) % 12;
    return Math.round(255 * (l - a * Math.max(-1, Math.min(k - 3, 9 - k, 1))));
  });
}
const luminance = (rgb) =>
  rgb
    .map((value) => value / 255)
    .map((v) => (v <= 0.04045 ? v / 12.92 : ((v + 0.055) / 1.055) ** 2.4))
    .reduce((sum, v, i) => sum + v * [0.2126, 0.7152, 0.0722][i], 0);
const contrast = (rgb) => (luminance(PAPER) + 0.05) / (luminance(rgb) + 0.05);

/** `#rrggbb` of the crest's first colour that can be read on the paper, darkened as much as that asks; null without one: the ink then. */
export function clubColour(pixels) {
  const colour = crestColours(pixels).find(
    ({ h }) => h < YELLOW.from || h > YELLOW.to,
  );
  if (!colour) return null;
  // The mean of a crest's pixels is duller than its colour: its edges are in it.
  const s = Math.min(0.92, Math.max(0.5, colour.s * 1.25));
  let l = Math.min(0.45, Math.max(0.2, colour.l)),
    rgb = rgbOfHsl(colour.h, s, l);
  while (contrast(rgb) < CONTRAST_MIN) rgb = rgbOfHsl(colour.h, s, (l -= 0.01));
  return `#${rgb.map((part) => part.toString(16).padStart(2, "0")).join("")}`;
}

const rgbOf = (hex) =>
  [1, 3, 5].map((at) => Number.parseInt(hex.slice(at, at + 2), 16));

/**
 * `face`: FACE.side × FACE.side RGBA pixels, or null; `bars`: ten numbers from 0 to 100, or null; `lit`: how many of the last
 * are in `colour` (`#rrggbb`, or null for ink). { data: RGB pixels, width, height }.
 */
export function drawPoster({ face, bars, lit = 0, colour = null }) {
  const kind = posterKind({ photo: face, bars });
  const rows = POSTER_ROWS[kind];
  const width = COLS * CELL,
    height = rows * CELL;
  const data = Buffer.alloc(width * height * 3);
  for (let i = 0; i < data.length; i += 3) data.set(PAPER, i);
  const strong = colour ? rgbOf(colour) : INK;
  const wide = COLS / COLUMNS;
  const highest = Math.max(1, ...(bars ?? []));
  const tallest = face
    ? Math.min(TALLEST.both, (UNDER_THE_MOUTH * 100) / highest)
    : TALLEST.bars;

  /** What a dot is: [its radius, in cells; its colour]. */
  function dot(col, row) {
    if (bars) {
      const n = Math.floor(col / wide),
        at = col - n * wide;
      // A match without a minute keeps one row: it was played without him.
      const tall = Math.max(1, Math.round((bars[n] / 100) * tallest));
      if (at >= 1 && at <= wide - 2 && rows - row <= tall)
        return [0.46, n >= COLUMNS - lit ? strong : GREY];
    }
    const x = col - FACE.left,
      y = row - FACE.top;
    if (face && x >= 0 && x < FACE.side && y >= 0 && y < FACE.side) {
      const i = (y * FACE.side + x) * 4,
        seen = face[i + 3] / 255;
      if (seen > 0.3) {
        // The neck goes back into the grid: the photo stops there.
        const left = Math.min(1, (FACE.side - 1 - y) / (FACE.side * 0.16));
        return [
          SMALL + (0.5 - SMALL) * Math.min(1, seen * 1.05) * left ** 0.7,
          [face[i], face[i + 1], face[i + 2]],
        ];
      }
    }
    return [SMALL, IDLE];
  }

  for (let row = 0; row < rows; row++)
    for (let col = 0; col < COLS; col++) {
      const [radius, rgb] = dot(col, row);
      const r = radius * CELL;
      for (let y = 0; y < CELL; y++)
        for (let x = 0; x < CELL; x++) {
          const far = Math.hypot(x + 0.5 - CELL / 2, y + 0.5 - CELL / 2);
          const cover = Math.min(1, Math.max(0, r - far + 0.5));
          if (!cover) continue;
          const at = ((row * CELL + y) * width + col * CELL + x) * 3;
          for (let c = 0; c < 3; c++)
            data[at + c] = Math.round(PAPER[c] + (rgb[c] - PAPER[c]) * cover);
        }
    }
  return { data, width, height };
}

/** The player's photo as `drawPoster` takes it. */
export const facePixels = (image) =>
  image
    .resize(FACE.side, FACE.side, { fit: "contain", background: "#0000" })
    .ensureAlpha()
    .raw()
    .toBuffer();
