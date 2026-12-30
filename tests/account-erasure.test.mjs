import test from "node:test";
import assert from "node:assert/strict";
import { setImmediate } from "node:timers/promises";
import { tree } from "./support/render-tree.mjs";
import { defaultI18nStub, React } from "./support/render-component.mjs";
import { lateReads, openPage } from "./support/drive-component.mjs";

test("the deletion can be cancelled before submitting, then stays visible through refusal or success", async (t) => {
  const request = lateReads(),
    navigation = [];
  const page = openPage(t);
  const account = {
    status: "signed-in",
    user: { id: "p1" },
    sync: { state: "synced" },
  };
  const load = tree({
    "next/navigation": {
      useRouter: () => ({
        prefetch() {},
        replace: (target) => navigation.push(target),
      }),
    },
    "i18n/I18nProvider.jsx": defaultI18nStub,
    "hooks/FootballContext.jsx": {
      useFootballData: () => ({ preferences: {}, preferencesReady: true }),
    },
    "hooks/ResearchContext.jsx": { useResearch: () => null },
    "hooks/useAccount.js": { useAccount: () => account },
    "hooks/useFantasySquads.js": { __esModule: true, default: () => ({}) },
    "services/auth-client.js": { authClient: async () => null },
    "services/account-switch.js": { accountSyncOn: () => true },
    "services/fantasy-client.js": {},
    "services/account-state.js": {
      eraseAccount: request.read,
      backFromPortal: () => false,
      fetchAccountBilling: async () => null,
    },
    "components/HomeCountryMenu.jsx": {},
    "components/CompetitionPicker.jsx": {},
  });
  const { DeleteAction, useAccountPage } = load("components/AccountParts.jsx");
  let state, controls;
  await React.act(async () => {
    controls = await page.mount(() => {
      state = useAccountPage();
      return DeleteAction({ page: state });
    });
    await setImmediate();
  });
  const form = (e) => e.type === "form";
  const type = (e) => e.type === "input";
  const action = (e) => e.type === "button" && e.props.type === "button";
  const submit = (e) => e.type === "button" && e.props.type === "submit";
  const failed = (e) => e.props.role === "alert";
  const disabled = () =>
    [type, action, submit].map((find) =>
      Boolean(controls.find(find).props.disabled),
    );
  await controls.fire(action);
  await controls.fire(type, "onChange", { target: { value: "SUPPRIMER" } });
  await controls.fire(action);
  assert.equal(controls.has(form), false);
  assert.equal(request.asked.length, 0);
  await controls.fire(action);
  assert.deepEqual(disabled(), [false, false, true]);
  await controls.fire(type, "onChange", { target: { value: "SUPPRIMER" } });
  await controls.fire(form, "onSubmit");
  assert.equal(state.leaving, true);
  // Opening Settings again remounts its controls while the same request is running.
  const reopened = await page.mount(DeleteAction, { page: state });
  assert.equal(
    reopened.find(action).props.disabled,
    true,
    "no second request after changing tabs",
  );
  assert.deepEqual(
    disabled(),
    [true, true, true],
    "a request already sent cannot be called off",
  );
  await request.answer(0, {
    ok: false,
    error: { code: "DELETION_UNAVAILABLE" },
  });
  assert.equal(controls.has(failed), true);
  await reopened.render({ page: state });
  assert.equal(reopened.has(failed), true, "failure survives a change of tab");
  assert.equal(state.leaving, false);
  assert.deepEqual(navigation, []);
  assert.deepEqual(disabled(), [false, false, false]);
  await controls.fire(form, "onSubmit");
  assert.equal(controls.has(failed), false);
  await request.answer(1, { ok: true });
  assert.equal(state.leaving, true);
  assert.deepEqual(navigation, ["/"]);
});
