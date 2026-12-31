"use client";
// The MCP server in « Paramètres », Assistants, shown when it is on: how to add Agonetic Sport to Claude, ChatGPT or Gemini
// (/plugins), the applications the account let in (/autoriser), then its personal keys, for an application that cannot
// sign in, and a new one, which is readable once. The store keeps a key's print alone (backend/account).
import { useEffect, useState } from "react";
import Link from "next/link";
import { KEY_NAME_MAX } from "../../../../shared/assistant-plans.js";
import { PLUGINS } from "../../../../shared/plugins.js";
import { useI18n } from "../../i18n/I18nProvider.jsx";
import { useTools } from "../../i18n/tools.js";
import { accountApi } from "../../services/account-state.js";
import { authClient } from "../../services/auth-client.js";
import { forgetOthers } from "../../services/authorize.js";
import CopyButton from "../CopyButton.jsx";
import { Skeleton } from "../UI.jsx";

const NAMES = PLUGINS.flatMap(({ name }) => name ?? []).join(", ");
const call = (...request) => accountApi().call(...request);
const QUIET = "account-btn-outline";

function Copy({ text, tl }) {
  return (
    <CopyButton
      className={QUIET}
      text={text}
      label={tl("mcp.copy")}
      done={tl("mcp.copied")}
    />
  );
}

function Line({ title, code, note, children }) {
  return (
    <div className="settings-row settings-key">
      <div className="settings-text">
        <b>{title}</b>
        {code && <code>{code}</code>}
        {note && <small>{note}</small>}
      </div>
      {children}
    </div>
  );
}

export default function AccountKeys() {
  const { t, formatDate, formatNumber } = useI18n();
  const { tl, ready } = useTools();
  const [held, setHeld] = useState(null);
  const [failed, setFailed] = useState("");
  const [busy, setBusy] = useState(false);
  const [name, setName] = useState("");
  // The key just made, whole; the id of the key or of the application about to lose its access.
  const [made, setMade] = useState(null);
  const [leaving, setLeaving] = useState(null);

  const read = () =>
    call("GET", "/keys").then(
      (answer) => {
        setHeld(answer);
        setFailed("");
        return forgetOthers(authClient, answer.apps);
      },
      () => setFailed("read"),
    );
  useEffect(() => {
    read();
  }, []);
  async function run(action) {
    setBusy(true);
    setFailed("");
    try {
      await action();
      await read();
    } catch {
      setFailed("write");
    }
    setBusy(false);
  }

  if (!ready || (!held && !failed))
    return (
      <div className="settings-row">
        <Skeleton label={t("account.loading")} lines={1} />
      </div>
    );
  if (!held)
    return (
      <Line title={tl("mcp.title")} note={tl("mcp.failed")}>
        <button type="button" className={QUIET} onClick={read}>
          {t("errors.retry")}
        </button>
      </Line>
    );
  const address =
    process.env.NEXT_PUBLIC_VEGA_MCP_ADDRESS || `${location.origin}/mcp`;
  const command =
    made &&
    `claude mcp add --transport http agonetic ${address} --header "Authorization: Bearer ${made.key}"`;
  const usedOn = ({ lastUsedOn }) =>
    lastUsedOn
      ? tl("mcp.used", { date: formatDate(lastUsedOn) })
      : tl("mcp.unused");
  /** What reads with the account, and the button that ends it, pressed twice. */
  const access = ({ id, title, note, sure, action, close }) => (
    <Line key={id} title={title} note={leaving === id ? sure : note}>
      {leaving === id && (
        <button
          type="button"
          className="account-btn-ghost"
          onClick={() => setLeaving(null)}
        >
          {t("account.cancel")}
        </button>
      )}
      <button
        type="button"
        className={leaving === id ? "account-btn-danger-outline" : QUIET}
        disabled={busy}
        onClick={() =>
          leaving === id
            ? run(() => close().then(() => setLeaving(null)))
            : setLeaving(id)
        }
      >
        {action}
      </button>
    </Line>
  );
  return (
    <>
      <Line title={tl("mcp.title")} note={NAMES}>
        <Link prefetch={false} className={QUIET} href="/plugins">
          {tl("mcp.add")}
        </Link>
      </Line>
      {(held.apps ?? []).map((app) =>
        access({
          id: app.clientId,
          title: app.name,
          note: [app.host, usedOn(app)].filter(Boolean).join(" · "),
          sure: tl("mcp.leaves"),
          action: tl("mcp.disconnect"),
          close: () =>
            call("POST", "/apps/remove", { body: { clientId: app.clientId } }),
        }),
      )}
      <Line title={tl("mcp.address")} code={address}>
        <Copy text={address} tl={tl} />
      </Line>
      {made && (
        <div className="settings-made" role="group" aria-label={made.name}>
          <Line title={made.name} code={made.key} note={tl("mcp.once")}>
            <Copy text={made.key} tl={tl} />
          </Line>
          <Line title="Claude Code" code={command}>
            <Copy text={command} tl={tl} />
          </Line>
          <button type="button" className={QUIET} onClick={() => setMade(null)}>
            {tl("mcp.done")}
          </button>
        </div>
      )}
      {held.keys.map((key) =>
        access({
          id: key.id,
          title: key.name,
          note: usedOn(key),
          sure: tl("mcp.sure"),
          action: tl("mcp.revoke"),
          async close() {
            await call("POST", "/keys/revoke", { body: { id: key.id } });
            if (made?.id === key.id) setMade(null);
          },
        }),
      )}
      {held.keys.length < held.max ? (
        <form
          className="settings-row settings-new"
          onSubmit={(event) => {
            event.preventDefault();
            run(async () => {
              setMade(
                await call("POST", "/keys", { body: { name: name.trim() } }),
              );
              setName("");
            });
          }}
        >
          <input
            value={name}
            maxLength={KEY_NAME_MAX}
            placeholder={tl("mcp.name")}
            aria-label={tl("mcp.name")}
            autoComplete="off"
            onChange={(event) => setName(event.target.value)}
          />
          <button className={QUIET} disabled={busy || !name.trim()}>
            {tl("mcp.create")}
          </button>
        </form>
      ) : (
        <Line title={tl("mcp.limit", { max: held.max })} />
      )}
      {failed && (
        <p className="account-error" role="alert">
          {tl("mcp.failed")}
        </p>
      )}
      {held.left && (
        <p className="settings-left">
          {tl("mcp.left", {
            hour: formatNumber(held.left.hour),
            month: formatNumber(held.left.month),
          })}
        </p>
      )}
    </>
  );
}
