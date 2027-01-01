// The sign-in form on an iPhone (28 December 2026):
//  F1  « Continuer avec Google » leaves the page with the form busy. The browser's back button brings that very page
//      back: every button stayed grey until a reload.
//  F2  « Code incorrect. » stayed under the field, in red, while the next code was typed.
//  F3  A code that has ended is still said while typing: whatever is typed is refused until another is sent (R4).
//  F4  When Safari offers the saved passwords, it leaves the page where it is and the keyboard covers the field just tapped:
//      the page moves by itself. Not when the field is in sight, nor when it is not the form's, nor when one has zoomed in.
//  F5  Hugo, on his iPhone: « remove the animations its not good ». On a phone no match is played above the form; the
//      clubs to choose from stay on « Créer un compte », and a computer keeps its scene.
//  F6  « Créer un compte » put the cursor in the e-mail field: on a phone the keyboard opened by itself and the page went up
//      to that field, half of the clubs off the screen. There the step's title has the focus, no field.
//  F7  Without its match, the block above the form was an empty framed panel, cut by the top of the screen (hugo, on his
//      iPhone: « ugly »). On a phone the logo and the cross stand on the page itself.
//  F8  A tap leaves an iPhone's link « hovered »: the cross came back blue. Only a real pointer colours a link it is on.
import assert from "node:assert/strict";
import fs from "node:fs/promises";
import path from "node:path";
import test from "node:test";
import { compile, React, root, src } from "./support/render-component.mjs";
import { lateReads, openPage } from "./support/drive-component.mjs";

const nothing = () => null;
const icons = new Proxy({}, { get: () => nothing, has: () => true });

/** The form of /connexion with an auth client that answers what the test says. */
async function open(t, { query = "", client, phone = false, research = null }) {
  const page = openPage(t);
  page.window.matchMedia = (query) => ({ matches: phone && query === "(max-width: 820px)", addEventListener() {}, removeEventListener() {} });
  const gone = [];
  page.window.location = { origin: "https://site.example", pathname: "/connexion", search: "", assign: (url) => gone.push(url) };
  page.window.sessionStorage = { getItem: () => null, setItem() {}, removeItem() {} };
  const { default: SignInPage } = await compile("views/SignInPage.jsx", {
    "next/link": { __esModule: true, default: nothing },
    "next/navigation": { useRouter: () => ({ replace() {} }), useSearchParams: () => new URLSearchParams(query) },
    "lucide-react": icons,
    "../components/StatarenaLogo.jsx": { __esModule: true, default: nothing },
    "../components/Boundary.jsx": { __esModule: true, default: nothing },
    "../components/ConsentSettingsLink.jsx": { __esModule: true, default: nothing },
    "../components/LanguagePicker.jsx": { __esModule: true, default: nothing },
    "../components/FollowedViews.jsx": {},
    "../components/UI.jsx": { Media: nothing },
    "../components/signin-scene-styles.js": { sceneStyles: "" },
    "../hooks/useAccount.js": { useAccount: () => ({ status: "signed-out" }) },
    "../hooks/useAfterReturn.js": await src("hooks/useAfterReturn.js"),
    "../hooks/useFieldInSight.js": await src("hooks/useFieldInSight.js"),
    "../hooks/ResearchContext.jsx": { useResearch: () => research },
    "../services/auth-client.js": { authClient: async () => client },
    "../services/account-state.js": { expectSession() {}, sessionChanged: async () => ({ status: "signed-out" }) },
    "../services/account-links.js": await src("services/account-links.js"),
    "../services/account-return.js": await src("services/account-return.js"),
    "../services/account-code.js": await src("services/account-code.js"),
    "../i18n/extra-client.js": { useI18nExtra() {} },
  });
  const route = SignInPage();
  const form = await page.mount(route.type, route.props);
  return { page, form, gone };
}

const google = (e) => e.props.className === "signin-google";
const field = (name) => (e) => e.type === "input" && e.props.name === name;
const alert = (e) => e.props.role === "alert";

test("the address and club stay with the pending signup until it succeeds or is refused", async (t) => {
  const signup = lateReads(), followed = [];
  const { page, form } = await open(t, {
    query: "mode=creer",
    client: { signUp: { email: signup.read } },
    research: { data: { lists: [] }, toggleFavorite: (club) => followed.push(club.id) },
  });
  const frame = () => form.find((e) => "onClub" in e.props).props;
  const password = () => form.find((e) => e.props.setPassword);
  const remove = () => form.find((e) => e.props.className === "signin-club").props.children.at(-1);
  const submit = () => form.fire((e) => e.type === "form", "onSubmit");
  await form.fire(field("email"), "onChange", { target: { value: "first@example.org" } });
  await React.act(() => password().props.setPassword("a-long-password"));
  await React.act(() => frame().onClub({ id: "c1", label: "One" }));
  await submit();
  assert.equal(signup.asked[0].params.email, "first@example.org");
  const input = await page.mount(password().type, password().props);
  assert.deepEqual([
    form.find(field("email")).props.readOnly, input.find(field("password")).props.readOnly,
    remove().props.disabled, Boolean(frame().onClub),
  ], [true, true, true, false]);
  await signup.answer(0, { error: { code: "NETWORK_ERROR" } });
  assert.equal(followed.length, 0);
  assert.ok(!form.find(field("email")).props.readOnly && !remove().props.disabled);
  await form.fire(field("email"), "onChange", { target: { value: "new@example.org" } });
  await React.act(() => frame().onClub({ id: "c2", label: "Two" }));
  await submit();
  await signup.answer(1, { data: { user: {} } });
  assert.equal(form.find((e) => e.props.className === "signin-address").props.children, signup.asked[1].params.email);
  assert.equal(signup.asked[1].params.email, "new@example.org");
  assert.deepEqual(followed, ["c2"]);
});

test("F1: the form is free again when the browser brings the page back from Google", async (t) => {
  const { page, form, gone } = await open(t, {
    client: { signIn: { social: async () => ({ data: { url: "https://accounts.example/" } }) } },
  });
  assert.equal(form.find(google).props.disabled, false);
  await form.fire(google);
  assert.deepEqual(gone, ["https://accounts.example/"]);
  assert.equal(form.find(google).props.disabled, true, "busy while the page leaves");
  // A first load is not a return.
  await React.act(() => page.window.emit("pageshow", { persisted: false }));
  assert.equal(form.find(google).props.disabled, true);
  await React.act(() => page.window.emit("pageshow", { persisted: true }));
  assert.equal(form.find(google).props.disabled, false);
});

/** The step that asks for the code of a forgotten password, once `refusal` answered a first code. */
async function refused(t, refusal) {
  const { form } = await open(t, {
    query: "mode=oubli",
    client: {
      emailOtp: { requestPasswordReset: async () => ({}), resetPassword: async () => ({ error: { code: refusal } }) },
      requestPasswordReset: async () => ({}),
      forgetPassword: { emailOtp: async () => ({}) },
    },
  });
  const type = (name, value) => form.fire(field(name), "onChange", { target: { value } });
  const submit = () => form.fire((e) => e.type === "form", "onSubmit");
  await type("email", "someone@site.example");
  await submit();
  assert.ok(form.has(field("code")), "the code is asked for");
  await type("code", "123456");
  const password = form.find((e) => e.props.setPassword);
  await React.act(() => password.props.setPassword("a-long-password"));
  await submit();
  assert.ok(form.has(alert), "the refusal is said");
  assert.equal(form.find(field("code")).props["aria-invalid"], true);
  await type("code", "6");
  return form;
}

test("F2: the refusal of a code goes with the first digit of the next one", async (t) => {
  const form = await refused(t, "INVALID_OTP");
  assert.equal(form.has(alert), false);
  assert.equal(form.find(field("code")).props["aria-invalid"], undefined);
});

test("a pending code check cannot erase the next attempt", async (t) => {
  const check = lateReads();
  const { form } = await open(t, {
    query: "mode=creer",
    client: { signUp: { email: async () => ({ data: { user: {} } }) }, emailOtp: { verifyEmail: check.read } },
  });
  const submit = () => form.fire((e) => e.type === "form", "onSubmit");
  await form.fire(field("email"), "onChange", { target: { value: "active@example.org" } });
  await React.act(() => form.find((e) => e.props.setPassword).props.setPassword("a-long-password"));
  await submit();
  const code = () => form.find(field("code")).props;
  await form.fire(field("code"), "onChange", { target: { value: "123456" } });
  await submit();
  assert.equal(check.asked[0].params.otp, "123456");
  assert.equal(code().readOnly, true);
  await check.answer(0, { error: { code: "INVALID_OTP" } });
  assert.ok(!code().readOnly);
  await form.fire(field("code"), "onChange", { target: { value: "654321" } });
  assert.equal(code().value, "654321");
});

test("the no-code notice belongs to the account just created", async (t) => {
  const { form } = await open(t, {
    query: "mode=creer",
    client: {
      signUp: { email: async () => ({ data: { user: {} } }) },
      signIn: { email: async () => ({ error: { code: "EMAIL_NOT_VERIFIED" } }) },
      emailOtp: { sendVerificationOtp: async () => ({}) },
    },
  });
  const submit = async (value) => {
    await form.fire(field("email"), "onChange", { target: { value } });
    await React.act(() => form.find((e) => e.props.setPassword).props.setPassword("a-long-password"));
    await form.fire((e) => e.type === "form", "onSubmit");
    assert.equal(form.find((e) => e.props.className === "signin-address").props.children, value);
  };
  const notice = (e) => e.props.className === "signin-known";
  await submit("signup@example.org");
  assert.ok(form.has(notice));
  await React.act(() => form.find(notice).props.children.at(-1).props.onClick());
  await submit("existing@example.org");
  assert.equal(form.has(notice), false);
});

test("F3: a code that has ended is said until another is sent", async (t) => {
  const form = await refused(t, "OTP_EXPIRED");
  assert.equal(form.has(alert), true);
});

test("F4: the field stays above the keyboard", async (t) => {
  const { useFieldInSight } = await src("hooks/useFieldInSight.js");
  const page = openPage(t);
  let resized = null, moves = 0;
  const view = { height: 369, scale: 1, addEventListener: (_, run) => (resized = run), removeEventListener: () => (resized = null) };
  page.window.visualViewport = view;
  const input = (top, bottom) => ({ matches: (name) => name === "input", getBoundingClientRect: () => ({ top, bottom }), scrollIntoView: () => (moves += 1) });
  const form = { current: { contains: (field) => field === page.window.document.activeElement && !field.isElsewhere } };
  const place = page.place();
  await place(React.createElement(() => (useFieldInSight(form), null)));
  const resize = (field, more) => {
    Object.assign(view, { scale: 1 }, more);
    page.window.document.activeElement = field;
    const before = moves;
    resized();
    return moves - before;
  };
  // The first tap on an iPhone 17e: the field at 416 to 474, the keyboard from 369.
  assert.equal(resize(input(416, 474)), 1);
  assert.equal(resize(input(-40, 18)), 1);
  assert.equal(resize(input(204, 262)), 0, "in sight");
  assert.equal(resize({ ...input(416, 474), isElsewhere: true }), 0, "another form's");
  assert.equal(resize({ ...input(416, 474), matches: () => false }), 0, "a button");
  assert.equal(resize(input(416, 474), { scale: 2 }), 0, "zoomed in");
  assert.equal(resize(null), 0);
  // Safari can pan the visual viewport with no change to the layout viewport.
  assert.deepEqual(
    [resize(input(18, 75), { offsetTop: 100 }), resize(input(400, 458))],
    [1, 0],
    "both edges of the visible area move"
  );
  await place(null);
  assert.equal(resized, null);
});

test("F4: switching fields with the keyboard already open needs no resize", async (t) => {
  const { useFieldInSight } = await src("hooks/useFieldInSight.js");
  const page = openPage(t);
  page.window.visualViewport = { height: 369, scale: 1, addEventListener() {}, removeEventListener() {} };
  let moves = 0;
  const form = { current: { contains: () => true } };
  const place = page.place();
  await place(React.createElement(() => (useFieldInSight(form), null)));
  const focus = (top) => {
    const field = { matches: () => true, getBoundingClientRect: () => ({ top, bottom: top + 58 }), scrollIntoView: () => moves++ };
    page.window.document.activeElement = field;
    page.window.document.emit("focusin", { target: field });
  };
  focus(160);
  assert.equal(moves, 0);
  focus(416);
  assert.equal(moves, 1);
  await place(null);
  focus(470);
  assert.equal(moves, 1);
});

for (const [name, options, shown] of [
  ["no match is played above the form on a phone", { phone: true }, false],
  ["a phone keeps the clubs to choose from", { phone: true, query: "mode=creer" }, true],
  ["a computer keeps its match", {}, true],
])
  test(`F5: ${name}`, async (t) => {
    const { page, form } = await open(t, options);
    const { type, props } = form.find((e) => "onClub" in e.props);
    const frame = await page.mount(type, props);
    assert.equal(frame.has((e) => e.props.fallback?.props.className === "scene-none"), shown);
  });

for (const [name, phone, expected] of [
  ["a phone opens no keyboard by itself on « Créer un compte »", true, ["title"]],
  ["a computer has the cursor in the first empty field", false, ["email"]],
])
  test(`F6: ${name}`, async (t) => {
    const { form } = await open(t, { phone });
    const focused = [];
    const part = (key) => ({ value: "", focus: () => focused.push(key) });
    form.find((e) => e.type === "form").props.ref.current = {
      contains: () => false,
      querySelectorAll: () => [part("email"), part("password")],
    };
    const [, title, signUp] = form.find((e) => e.props.className === "signin-switch").props.children;
    if (title.props.ref) title.props.ref.current = part("title");
    assert.deepEqual(focused, [], "the first screen moves nothing");
    await React.act(() => signUp.props.onClick());
    assert.deepEqual(focused, expected);
  });

const css = async (name) => (await fs.readFile(path.join(root, "dashboard/frontend/src", name), "utf8")).replace(/\s+/g, " ");

test("F7: no frame around the logo on a phone", async () => {
  const phone = (await css("account.css")).match(/@media \(max-width: 820px\) \{ \.signin \{.*?\.signin-stage \{([^}]*)\}/)?.[1] || "";
  assert.match(phone, /border-radius: 0;/);
  assert.match(phone, /background: none;/);
  assert.match(phone, /box-shadow: none;/);
  const scene = (await css("components/signin-scene-styles.js")).split("@media (max-width:820px)")[1];
  assert.match(scene, /\.scene \.scene-mark\{display:none\}/, "the chosen club's large crest was cut by the same edge");
});

test("F8: a tap does not colour a link", async () => {
  const styles = await css("styles.css");
  assert.match(styles, /@media \(hover: hover\) \{ a:hover \{ color: var\(--accent-dark\); \} \}/);
  assert.equal(styles.match(/(?<![\w.-] ?)a:hover \{/g)?.length, 1);
  assert.match(await css("account.css"), /\.signin-close:hover \{ color: var\(--ink-strong\); \}/);
});
