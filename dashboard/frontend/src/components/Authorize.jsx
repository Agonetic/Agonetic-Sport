"use client";
// /autoriser: an application (Claude, ChatGPT, Gemini) asks to read with this account, and the person accepts or not.
// Neon Auth is the authority: it signed the request, checks the answer and sends the person back. `entering`, on
// /autoriser/connexion: the person signs in first if they must, then the request goes on by itself.
import { useEffect, useRef, useState } from "react";
import { useRouter } from "next/navigation";
import { useAccount } from "../hooks/useAccount.js";
import { translate } from "../i18n/engine.js";
import { useI18n } from "../i18n/I18nProvider.jsx";
import { signInHref } from "../services/account-links.js";
import { accountApi, refreshSession } from "../services/account-state.js";
import { authClient } from "../services/auth-client.js";
import {
  ENTER_PATH,
  keepRequest,
  keptRequest,
  letIn,
  nameOf,
  requestOf,
} from "../services/authorize.js";
import DotLoader from "./DotLoader.jsx";
import s from "./Authorize.module.css";

/** One call of Neon's: its data, or an error thrown. A good answer to `continue` and `consent` leaves the page. */
async function call(work) {
  const { data, error } = await work((await authClient()).oauth2);
  if (error) throw error;
  return data;
}

export default function Authorize({ copy, entering = false }) {
  const { lang } = useI18n();
  const { status, user } = useAccount();
  const router = useRouter();
  const [request, setRequest] = useState(null);
  const [name, setName] = useState(null);
  // "" | "expired" | "failed" | "limit" | "busy" | "done"
  const [state, setState] = useState("");
  const isAsked = useRef(false);

  useEffect(() => {
    const found = requestOf(location.search || (entering ? keptRequest() : ""));
    if (!found) return setState("expired");
    setRequest(found);
    refreshSession({ force: true });
    return undefined;
  }, [entering]);

  useEffect(() => {
    if (!request || isAsked.current) return;
    if (status === "signed-out") {
      isAsked.current = true;
      keepRequest(request.query);
      router.replace(signInHref(ENTER_PATH));
    } else if (status === "signed-in") {
      isAsked.current = true;
      const asked = entering
        ? call((oauth2) =>
            oauth2.continue({ selected: true, oauth_query: request.query }),
          )
        : call((oauth2) =>
            oauth2.publicClient({ query: { client_id: request.clientId } }),
          ).then((client) => setName(nameOf(client?.client_name) || copy.app));
      asked.catch(() => setState("failed"));
    }
  }, [request, status, entering, router, copy]);

  async function answer(accept) {
    setState("busy");
    // Another tab may have signed in as somebody else: nothing is agreed to for an account the page did not show.
    const { user: now } = await refreshSession({ force: true });
    if (now?.id !== user?.id) return setState(now ? "" : "failed");
    const consent = () =>
      call((oauth2) => oauth2.consent({ accept, oauth_query: request.query }));
    try {
      if (accept)
        await letIn(request, name, { call: accountApi().call, consent });
      else await consent();
      // An application of the device opens by itself, and this page stays behind it.
      setState("done");
    } catch (error) {
      if (error?.code === "APPS_LIMIT") setState("limit");
      else setState(requestOf(request.query) ? "failed" : "expired");
    }
  }

  const say = (key, values) => translate(copy, key, values, lang);
  if (["expired", "failed", "limit", "done"].includes(state))
    return (
      <p className={s.end} role={state === "done" ? "status" : "alert"}>
        {copy[state]}
      </p>
    );
  if (entering || !name)
    return (
      <p className={s.end} role="status">
        <DotLoader>{copy.loading}</DotLoader>
      </p>
    );
  const { scopes, returns } = request;
  const reads = [
    copy.data,
    scopes.has("profile") && copy.name,
    scopes.has("email") && copy.email,
    scopes.has("offline_access") && copy.stay,
  ].filter(Boolean);
  return (
    <div className={s.page}>
      <h1>{say("title", { app: name })}</h1>
      <p>{say("account", { email: user?.email ?? "" })}</p>
      <h2>{copy.can}</h2>
      <ul>
        {reads.map((one) => (
          <li key={one}>{one}</li>
        ))}
      </ul>
      <p>{copy.never}</p>
      <p>
        {returns &&
          (returns === "local"
            ? copy.local
            : say("host", { host: returns }))}{" "}
        {copy.sure}
      </p>
      <div className={s.actions}>
        <button
          type="button"
          className={`${s.pill} ${s.main}`}
          disabled={state === "busy"}
          onClick={() => answer(true)}
        >
          {copy.allow}
        </button>
        <button
          type="button"
          className={s.pill}
          disabled={state === "busy"}
          onClick={() => answer(false)}
        >
          {copy.deny}
        </button>
      </div>
    </div>
  );
}
