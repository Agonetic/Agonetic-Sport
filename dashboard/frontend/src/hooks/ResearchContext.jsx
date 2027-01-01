"use client";
import { Skeleton } from "../components/UI.jsx";
import React, {
  createContext,
  lazy,
  Suspense,
  useCallback,
  useContext,
  useEffect,
  useMemo,
  useRef,
  useState,
} from "react";
import {
  cleanEntry,
  cleanResearch,
  cleanSettings,
  comparisonKey,
  EMPTY_RESEARCH,
  FAVORITE_LIMITS,
  onFavoriteLimit,
  RESEARCH_KEY,
} from "../services/research-storage.js";
import {
  createBrowserStateStore,
  useBrowserState,
} from "../services/browser-state.js";
import { useI18n } from "../i18n/I18nProvider.jsx";
import PlansLink from "../components/PlansLink.jsx";
import { signInHref } from "../services/account-links.js";
import { refusedBy } from "../services/list-limits.js";
import { paywallMode } from "../services/plan-access.js";
import { useLevel } from "./useAccess.js";
const ComparisonDialog = lazy(
  () => import("../components/PlayerComparison.jsx"),
);
const Context = createContext(null);
const researchStore = createBrowserStateStore({
  key: RESEARCH_KEY,
  storage: "localStorage",
  fallback: EMPTY_RESEARCH,
  normalize: cleanResearch,
});
export const useResearch = () => useContext(Context);

// The button describes an add or a removal on the list shown. Another tab
// may already have done it, or saved other entries since the last render.
function toggle(stored, entry, matches, selected = stored.some(matches)) {
  if (selected) return stored.filter((item) => !matches(item));
  return stored.some(matches) ? stored : [...stored, entry];
}

/** Where a refused favourite leads: a free account, or the plan that takes it. */
function ToastOffer({ offer }) {
  const { t } = useI18n();
  if (offer === "account")
    return (
      <a
        className="button"
        href={signInHref("/", { create: true })}
        onClick={(event) => {
          const { pathname, search, hash } = window.location;
          event.currentTarget.href = signInHref(pathname + search + hash, {
            create: true,
          });
        }}
      >
        {t("account.signUp")}
      </a>
    );
  return (
    <PlansLink className="button" plan={offer}>
      {t("account.plan.upgrade", { plan: t(`account.plan.${offer}`) })}
    </PlansLink>
  );
}
export function ResearchProvider({ children, initialState }) {
  const { t } = useI18n();
  const tRef = useRef(t);
  tRef.current = t;
  const serverData = useMemo(
    () =>
      initialState
        ? {
            ...EMPTY_RESEARCH,
            lists: [
              {
                id: "main",
                name: "Ma sélection",
                entries: [
                  ...(initialState.personalTeams || []).map((id) => ({
                    kind: "clubs",
                    id,
                  })),
                  ...(initialState.personalPlayers || []).map((id) => ({
                    kind: "players",
                    id,
                  })),
                ],
              },
            ],
          }
        : EMPTY_RESEARCH,
    [initialState],
  );
  const [data, setData, ready] = useBrowserState(researchStore, serverData);
  const [message, setText] = useState("");
  const [offer, setOffer] = useState(null);
  const setMessage = useCallback((text, next = null) => {
    setText(text);
    setOffer(next);
  }, []);
  const level = useLevel();
  const levelRef = useRef(level);
  levelRef.current = paywallMode() ? level : null;
  const [comparing, setComparing] = useState(false);
  const [comparisonKind, setComparisonKind] = useState("players");
  const explainLimit = useCallback((kind) => {
    setMessage(
      tRef.current(
        kind === "lists" ? "research.listsFull" : "research.listFull",
      ),
    );
  }, []);
  useEffect(() => onFavoriteLimit(explainLimit), [explainLimit]);
  // `own`: the person adds to their lists here, so the plan's limits count (services/list-limits.js).
  const update = useCallback(
    (action, { own = false } = {}) => {
      let rejected,
        refused = null,
        madeListRoom = false,
        madeEntryRoom = false;
      const saved = setData((before) => {
        const next = typeof action === "function" ? action(before) : action;
        // Check the fresh browser state, including edits made in another tab,
        // before normalization would silently truncate the attempted addition.
        if (next.lists.length > FAVORITE_LIMITS.lists) rejected = "lists";
        else if (
          next.lists.some(
            (list) => list.entries.length > FAVORITE_LIMITS.entries,
          )
        )
          rejected = "entries";
        refused = own && refusedBy(before, next, levelRef.current);
        if (rejected || refused) return before;
        // A merge can change the active list just as it reports a star or
        // list that did not fit. Clear a notice only when its limit eased.
        madeListRoom =
          before.lists.length === FAVORITE_LIMITS.lists &&
          next.lists.length < FAVORITE_LIMITS.lists;
        const active = (state) =>
          state.lists.find((list) => list.id === state.activeList);
        madeEntryRoom =
          active(before)?.entries.length === FAVORITE_LIMITS.entries &&
          active(next)?.entries.length < FAVORITE_LIMITS.entries;
        return next;
      });
      if (rejected) explainLimit(rejected);
      else if (refused)
        setMessage(
          tRef.current(`research.plan.${refused.reason}`, refused.limits),
          refused.reason === "account" ? "account" : refused.plan,
        );
      else if (!saved) setMessage(tRef.current("research.storageUnavailable"));
      else if (madeListRoom || madeEntryRoom)
        setMessage((previous) =>
          (madeEntryRoom && previous === tRef.current("research.listFull")) ||
          (madeListRoom && previous === tRef.current("research.listsFull"))
            ? ""
            : previous,
        );
    },
    [setData, explainLimit, setMessage],
  );
  const currentList = useMemo(
    () =>
      data.lists.find((list) => list.id === data.activeList) || data.lists[0],
    [data.lists, data.activeList],
  );
  const toggleFavorite = useCallback(
    (value, { own = true, selected } = {}) => {
      const entry = cleanEntry(value);
      if (!entry) return;
      update(
        (previous) => ({
          ...previous,
          lists: previous.lists.map((list) =>
            list.id !== currentList.id
              ? list
              : {
                  ...list,
                  entries: toggle(
                    list.entries,
                    entry,
                    (item) => item.kind === entry.kind && item.id === entry.id,
                    selected,
                  ),
                },
          ),
        }),
        { own },
      );
    },
    [update, currentList.id],
  );
  const toggleComparison = useCallback(
    (value) => {
      const entry = cleanEntry({ ...value, kind: "players" });
      if (!entry?.season) return;
      const key = comparisonKey(entry);
      update((previous) => {
        const matches = (item) => comparisonKey(item) === key;
        const comparison = toggle(
          previous.comparison,
          entry,
          matches,
          data.comparison.some(matches),
        );
        if (comparison.length > 4) {
          setMessage(tRef.current("research.compareMax4"));
          return previous;
        }
        setComparisonKind("players");
        return { ...previous, comparison };
      });
    },
    [data.comparison, update],
  );
  const setSettings = useCallback(
    (patch) =>
      update((previous) => ({
        ...previous,
        settings: cleanSettings({ ...previous.settings, ...patch }),
      })),
    [update],
  );
  // Every bookmark checks the same list. Clubs and nations can share a team id.
  const isFavorite = useMemo(() => {
    const saved = new Set(
      currentList.entries.map(({ kind, id }) => kind + ":" + id),
    );
    return (kind, id) => saved.has(kind + ":" + id);
  }, [currentList.entries]);
  const isComparing = useCallback(
    (entry) =>
      data.comparison.some(
        (item) => comparisonKey(item) === comparisonKey(entry),
      ),
    [data.comparison],
  );
  const value = useMemo(
    () => ({
      data,
      ready,
      update,
      currentList,
      toggleFavorite,
      toggleComparison,
      comparing,
      setComparing,
      comparisonKind,
      setComparisonKind,
      message,
      setMessage,
      setSettings,
      isFavorite,
      isComparing,
    }),
    [
      data,
      ready,
      update,
      currentList,
      toggleFavorite,
      toggleComparison,
      comparing,
      comparisonKind,
      message,
      setSettings,
      isFavorite,
      isComparing,
    ],
  );
  return (
    <Context.Provider value={value}>
      {children}
      {message && (
        <div className="research-toast" role="status">
          {message}
          {offer && <ToastOffer offer={offer} />}
          <button
            className="button button-ghost"
            aria-label={t("research.closeAlert")}
            onClick={() => setMessage("")}
          >
            ×
          </button>
        </div>
      )}
      {comparing && (
        <Suspense
          fallback={<Skeleton label={t("research.loadingComparison")} />}
        >
          <ComparisonDialog onClose={() => setComparing(false)} />
        </Suspense>
      )}
    </Context.Provider>
  );
}
