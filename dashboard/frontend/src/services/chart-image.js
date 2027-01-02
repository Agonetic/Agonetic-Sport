/**
 * The chart of an answer as a picture to share: what the reader has on the screen (measure, minutes, lines), drawn
 * again on a canvas in the page's own colours and type, and signed. Loaded by the button of
 * components/AssistantChart.jsx or AssistantComparison.jsx, so the page does not carry it. Tests: tests/assistant-chart.test.mjs.
 */

import { SITE_HOST } from "../brand-config.js";

const WIDTH = 1080,
  EDGE = 60,
  ROW = 78,
  HEAD = 26,
  NAMES = 400,
  VALUES = 110,
  /** Two figures, before and after. */
  SHIFTS = 250,
  LOGO = { width: 170, height: 37 };

/** `text` cut to `room`, with an ellipsis; `measure` gives a text's width. */
export function fit(text, room, measure) {
  if (measure(text) <= room) return text;
  const letters = [...text];
  while (letters.length && measure(`${letters.join("").trimEnd()}…`) > room)
    letters.pop();
  return `${letters.join("").trimEnd()}…`;
}

/** `text` in lines no wider than `room`, cut between its parts (« a · b ») while each holds on a line. */
export function wrap(text, room, measure) {
  const parts = text.split(" · ");
  if (parts.length > 1 && parts.every((part) => measure(`${part} ·`) <= room))
    text = parts.map((part) => part.replaceAll(" ", "\u00a0")).join("\u00a0· ");
  const lines = [];
  for (const word of text.split(" ")) {
    const longer = lines.length ? `${lines.at(-1)} ${word}` : word;
    if (lines.length && measure(longer) <= room)
      lines[lines.length - 1] = longer;
    else lines.push(word);
  }
  return lines;
}

/** The picture's file name, from what it shows: whole words, 80 letters at most. */
export function fileNameOf(...parts) {
  const words = ["agonetic", ...parts]
    .join(" ")
    .normalize("NFD")
    .replace(/\p{M}/gu, "")
    .toLowerCase()
    .match(/[\p{L}\p{N}]+/gu);
  let name = words[0];
  for (const word of words.slice(1)) {
    if (name.length + word.length >= 80) break;
    name += `-${word}`;
  }
  return `${name}.png`;
}

const pictureOf = (src) =>
  new Promise((resolve) => {
    const image = new Image();
    image.onload = () => resolve(image);
    // Without its mark the picture is still worth sharing.
    image.onerror = () => resolve(null);
    image.src = src;
  });

/**
 * `lines`: [{ name, team?, value, share, was? }], the value as it is read, its share of the longest bar and the one it had
 * before; or, under `heads`, a comparison's: [{ name, team?, cells: [{ text, place, isHighest }] }].
 */
async function draw({ title, under, lines, heads: columns = [] }, figure) {
  const colour = (node) => getComputedStyle(node).color;
  const ink = colour(figure.querySelector("strong"));
  const muted = colour(figure.querySelector("figcaption"));
  const { fontFamily } = getComputedStyle(figure);
  const isDark = document.documentElement.dataset.theme !== "light";
  const logo = await pictureOf(
    `/branding/agonetic/logo-${isDark ? "dark" : "light"}.svg`,
  );
  const canvas = document.createElement("canvas");
  const pen = canvas.getContext("2d");
  const type = (size, weight = 400) => `${weight} ${size}px ${fontFamily}`;
  const widthIn = (font) => (text) => {
    pen.font = font;
    return pen.measureText(text).width;
  };
  const write = (text, x, y, font, fill) => {
    pen.font = font;
    pen.fillStyle = fill;
    pen.fillText(text, x, y);
  };
  const room = WIDTH - 2 * EDGE;
  const heads = wrap(title, room, widthIn(type(44, 600)));
  const subs = wrap(under, room, widthIn(type(26)));
  const from = EDGE + NAMES + 24;
  const column = (WIDTH - EDGE - from) / columns.length;
  const labels = columns.map((text) =>
    wrap(text, column - 16, widthIn(type(20))),
  );
  const labelled = Math.max(0, ...labels.map((label) => label.length)) * HEAD;
  const top = EDGE + heads.length * 54 + subs.length * 36 + 34 + labelled;
  canvas.width = WIDTH;
  canvas.height = top + lines.length * ROW + 40 + LOGO.height + EDGE;

  pen.fillStyle = getComputedStyle(document.body).backgroundColor;
  pen.fillRect(0, 0, WIDTH, canvas.height);
  heads.forEach((line, i) =>
    write(line, EDGE, EDGE + 40 + i * 54, type(44, 600), ink),
  );
  subs.forEach((line, i) =>
    write(line, EDGE, EDGE + heads.length * 54 + 28 + i * 36, type(26), muted),
  );

  labels.forEach((label, i) =>
    label.forEach((line, n) =>
      write(
        line,
        from + i * column,
        top - (label.length - n) * HEAD + 16,
        type(20),
        muted,
      ),
    ),
  );
  const isShift = lines.some(({ was }) => Number.isFinite(was));
  const longest = WIDTH - EDGE - (isShift ? SHIFTS : VALUES) - from;
  lines.forEach(({ name, team, value, share, was, cells }, i) => {
    const middle = top + i * ROW + ROW / 2;
    const cut = (text, font) => fit(text, NAMES, widthIn(font));
    write(
      cut(name, type(28, 500)),
      EDGE,
      middle + (team ? -4 : 10),
      type(28, 500),
      ink,
    );
    if (team) {
      const font = type(widthIn(type(21))(team) > NAMES ? 18 : 21);
      write(cut(team, font), EDGE, middle + 25, font, muted);
    }
    cells?.forEach(({ text, place, isHighest }, n) => {
      const left = from + n * column;
      write(text, left, middle + 2, type(27, isHighest ? 600 : 400), ink);
      if (place === null) return;
      pen.fillStyle = muted;
      pen.globalAlpha = 0.25;
      pen.fillRect(left, middle + 16, column - 20, 7);
      pen.globalAlpha = 1;
      pen.fillStyle = isHighest ? ink : muted;
      pen.fillRect(left, middle + 16, (column - 20) * place, 7);
    });
    if (cells) return;
    const bar = (part, alpha) => {
      pen.globalAlpha = alpha;
      pen.fillStyle = ink;
      pen.beginPath();
      pen.roundRect(
        from,
        middle - 9,
        Math.max(2, longest * part),
        18,
        [0, 6, 6, 0],
      );
      pen.fill();
      pen.globalAlpha = 1;
    };
    // What is lost stays, pale, up to the line of what it was before.
    if (was > share) bar(was, 0.2);
    bar(share, 1);
    if (Number.isFinite(was)) {
      pen.fillStyle = muted;
      pen.fillRect(from + longest * was, middle - 18, 3, 36);
    }
    const end = from + longest * Math.max(share, was || 0) + 14;
    write(value, end, middle + 10, type(28, 600), ink);
  });

  const foot = canvas.height - EDGE;
  if (logo)
    pen.drawImage(logo, EDGE, foot - LOGO.height, LOGO.width, LOGO.height);
  pen.textAlign = "right";
  write(SITE_HOST, WIDTH - EDGE, foot - 9, type(24), muted);
  return new Promise((resolve) => canvas.toBlob(resolve, "image/png"));
}

function save(file) {
  const link = document.createElement("a");
  link.href = URL.createObjectURL(file);
  link.download = file.name;
  link.click();
  setTimeout(() => URL.revokeObjectURL(link.href), 60_000);
}

/** The picture given to the phone's own share sheet, or saved where there is a mouse. */
export async function shareChart(shown, figure) {
  const file = new File(
    [await draw(shown, figure)],
    fileNameOf(shown.title, shown.under),
    { type: "image/png" },
  );
  if (
    !matchMedia("(pointer: coarse)").matches ||
    !navigator.canShare?.({ files: [file] })
  )
    return save(file);
  try {
    await navigator.share({ files: [file] });
  } catch (error) {
    // Closed by the reader; anything else, the picture is saved instead.
    if (error.name !== "AbortError") save(file);
  }
}
