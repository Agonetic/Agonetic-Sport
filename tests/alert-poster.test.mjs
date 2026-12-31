// The picture of an alert's e-mail (/api/alert-image): FAILURE_MODES.md of backend/account, section 22, L19 to L24.
import assert from "node:assert/strict";
import { createRequire } from "node:module";
import { afterEach, test } from "node:test";
import { GET } from "../dashboard/frontend/app/api/alert-image/route.js";
import { API_ORIGIN } from "../dashboard/frontend/src/api-origin.js";
import { COLS, clubColour, drawPoster } from "../dashboard/frontend/src/server/alert-poster.js";
import { POSTER_ROWS, crestPath, pictureFile, posterPath, readPoster } from "../dashboard/shared/alert-poster.js";
import { posterPage } from "../dashboard/shared/mail-poster.js";

const sharp = createRequire(new URL("../dashboard/frontend/package.json", import.meta.url))("sharp");
const SITE = "https://site.example";
const [PHOTO, CREST] = ["a", "b"].map((letter) => `${letter.repeat(64)}.webp`);
const TEN = [0, 100, 40, 52, 58, 26, 55, 43, 79, 56];
const ask = (path) => GET(new Request(SITE + path));
const flat = (background, side = 192) => sharp({ create: { width: side, height: side, channels: 4, background } }).webp({ lossless: true }).toBuffer();
const realFetch = globalThis.fetch;
afterEach(() => (globalThis.fetch = realFetch));
/** The API's copies, by file name; what is not there is a 404. */
function copies(files) {
  const asked = [];
  globalThis.fetch = async (url) => {
    asked.push(String(url));
    const body = files[String(url).split("/").at(-1)];
    return body ? new Response(body, { headers: { "content-type": "image/webp", "content-length": String(body.length) } }) : new Response(null, { status: 404 });
  };
  return asked;
}

test("L22 one address a picture, which says all that is drawn; any other is refused before anything is read", async () => {
  const path = posterPath({ photo: PHOTO, crest: CREST, bars: TEN, lit: 5 });
  assert.deepEqual(readPoster(new URL(SITE + path)), { photo: PHOTO, crest: CREST, bars: TEN, lit: 5 });
  assert.deepEqual(readPoster(new URL(SITE + crestPath(CREST))), { photo: null, crest: CREST, bars: null, lit: 0 });
  assert.equal(posterPath({ crest: CREST }), null);
  assert.equal(pictureFile(`https://cdn.example/images/players/${PHOTO}`), PHOTO);
  for (const url of [null, undefined, 3, "", "https://cdn.example/face.webp", `https://cdn.example/${PHOTO}?x=1`, `https://cdn.example/${"a".repeat(64)}.svg`]) assert.equal(pictureFile(url), null);
  const asked = copies({});
  const forged = ["/api/alert-image", `${path}&x=1`, path.replace("lit=5", "lit=11"), path.replace("lit=5", "lit=05"), path.replace("0-100", "0-101"), path.replace("0-100", "00-100"), path.replace("0-100-", ""), path.replace(PHOTO, "..%2Fsecret"), path.replace(PHOTO, "https%3A%2F%2Fevil.example%2Fa.webp"), `${path}&photo=${PHOTO}`];
  for (const bad of forged) assert.equal((await ask(bad)).status, 400, bad);
  assert.deepEqual(asked, []);
});

test("L19 the picture: a PNG at twice its size, the club's colour told to who sends the e-mail, kept for good", async () => {
  const asked = copies({ [PHOTO]: await flat("#6b4a3a"), [CREST]: await flat("#c01020") });
  const response = await ask(posterPath({ photo: PHOTO, crest: CREST, bars: TEN, lit: 5 }));
  assert.deepEqual([response.status, response.headers.get("content-type")], [200, "image/png"]);
  assert.match(response.headers.get("cache-control"), /immutable/);
  assert.match(response.headers.get("x-club-colour"), /^#[0-9a-f]{6}$/);
  const png = Buffer.from(await response.arrayBuffer()), { width, height } = await sharp(png).metadata();
  assert.deepEqual([width, height], [1200, POSTER_ROWS.both * 12]);
  assert.ok(png.length < 200_000, `${png.length} bytes`);
  assert.deepEqual(asked.sort(), [PHOTO, CREST].map((file) => `${API_ORIGIN}/data/sources/v2/images/${file}`));
  const crest = await ask(crestPath(CREST));
  assert.deepEqual([crest.status, (await sharp(Buffer.from(await crest.arrayBuffer())).metadata()).format], [200, "png"]);
});

test("L20 a photo or a crest that does not come, or is no picture: no half picture, and nothing kept", async () => {
  const path = posterPath({ photo: PHOTO, crest: CREST, bars: TEN, lit: 5 });
  for (const files of [{}, { [PHOTO]: await flat("#6b4a3a") }, { [CREST]: await flat("#c01020") }, { [PHOTO]: Buffer.from("not a picture"), [CREST]: await flat("#c01020") }]) {
    copies(files);
    const response = await ask(path);
    assert.deepEqual([response.status, response.headers.get("cache-control")], [502, "no-store"]);
  }
});

const CELL = 12;
/** The colour at the middle of a dot. */
const at = ({ data, width }, col, row) => [...data.subarray(((row * CELL + CELL / 2) * width + col * CELL + CELL / 2) * 3).subarray(0, 3)];
const faceOf = (...rgba) => Buffer.from(Array.from({ length: 70 * 70 }, () => rgba).flat());

test("L23 a face keeps the photo's own colour, whatever the skin, and the columns stay under the mouth", () => {
  for (const skin of [[43, 29, 22], [92, 62, 48], [236, 200, 180]]) assert.deepEqual(at(drawPoster({ face: faceOf(...skin, 255), bars: null }), 50, 30), skin);
  const all = drawPoster({ face: faceOf(92, 62, 48, 255), bars: Array(10).fill(100), lit: 5, colour: "#093877" });
  const rows = POSTER_ROWS.both, column = (col) => Array.from({ length: rows }, (_, row) => at(all, col, row));
  const tall = (col, rgb) => column(col).filter((dot) => dot.join() === rgb.join()).length;
  // The last five in the club's colour, the five before in grey.
  assert.deepEqual([tall(45, [169, 168, 162]), tall(55, [9, 56, 119])], [32, 32]);
  // A match without a minute keeps one row.
  assert.equal(at(drawPoster({ face: null, bars: Array(10).fill(0), lit: 0 }), 5, POSTER_ROWS.bars - 1).join(), "169,168,162");
  assert.equal(all.width, COLS * CELL);
});

test("L23 the club's colour can be read on the page: a yellow, a white or a near black crest too", () => {
  const paper = [242, 241, 237];
  const light = (rgb) => rgb.map((v) => v / 255).map((v) => (v <= 0.04045 ? v / 12.92 : ((v + 0.055) / 1.055) ** 2.4)).reduce((sum, v, i) => sum + v * [0.2126, 0.7152, 0.0722][i], 0);
  for (const rgb of [[255, 221, 0], [255, 255, 255], [10, 10, 12], [192, 16, 32], [0, 160, 220], [120, 220, 60]]) {
    const colour = clubColour(Uint8ClampedArray.from(Array.from({ length: 96 * 96 }, () => [...rgb, 255]).flat()));
    if (!colour) continue;
    const drawn = [1, 3, 5].map((i) => Number.parseInt(colour.slice(i, i + 2), 16));
    const contrast = (light(paper) + 0.05) / (light(drawn) + 0.05);
    assert.ok(contrast >= 3, `${rgb} drawn ${colour}: ${contrast.toFixed(2)}`);
  }
});

test("L24 the page: what somebody typed is text, a long name fits, nothing is left of what is not there", () => {
  const bad = '"><img src=x onerror=1>&';
  const page = { lang: "fr", subject: bad, label: bad, title: bad, name: bad, about: bad, crest: null, picture: null, figures: [{ value: bad, text: bad, colour: null }], sentence: bad, note: bad, action: [bad, bad], more: "", why: bad, manage: [bad, bad], site: SITE, contact: "help@site.example" };
  const html = posterPage(page);
  assert.ok(!html.includes("<img src=x") && html.includes("&lt;img src=x onerror=1&gt;&amp;"));
  const bare = posterPage({ ...page, name: "Jean-Philippe Vandenbroeckhoven", figures: [], sentence: null, note: null });
  assert.ok(bare.includes("Vandenbroeckhoven"));
  assert.doesNotMatch(bare, /undefined|null|NaN|alert-image/);
});
