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
  const [message, setMessage] = useState("");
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
  const update = useCallback(
    (action) => {
      let rejected,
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
        if (rejected) return before;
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
      else if (!saved) setMessage(tRef.current("research.storageUnavailable"));
      else if (madeListRoom || madeEntryRoom)
        setMessage((previous) =>
          (madeEntryRoom && previous === tRef.current("research.listFull")) ||
          (madeListRoom && previous === tRef.current("research.listsFull"))
            ? ""
            : previous,
        );
    },
    [setData, explainLimit],
  );
  const currentList = useMemo(
    () =>
      data.lists.find((list) => list.id === data.activeList) || data.lists[0],
    [data.lists, data.activeList],
  );
  const toggleFavorite = useCallback(
    (value) => {
      const entry = cleanEntry(value);
      if (!entry) return;
      update((previous) => ({
        ...previous,
        lists: previous.lists.map((list) =>
          list.id !== previous.activeList
            ? list
            : {
                ...list,
                entries: list.entries.some(
                  (item) => item.kind === entry.kind && item.id === entry.id,
                )
                  ? list.entries.filter(
                      (item) =>
                        !(item.kind === entry.kind && item.id === entry.id),
                    )
                  : [...list.entries, entry],
              },
        ),
      }));
    },
    [update],
  );
  const toggleComparison = useCallback(
    (value) => {
      const entry = cleanEntry({ ...value, kind: "players" });
      if (!entry?.season) return;
      const key = comparisonKey(entry);
      const exists = data.comparison.some(
        (item) => comparisonKey(item) === key,
      );
      if (!exists && data.comparison.length >= 4) {
        setMessage(tRef.current("research.compareMax4"));
        return;
      }
      setComparisonKind("players");
      update((previous) => ({
        ...previous,
        comparison: exists
          ? previous.comparison.filter((item) => comparisonKey(item) !== key)
          : [...previous.comparison, entry],
      }));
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
    const byKind = new Map();
    for (const { kind, id } of currentList.entries) {
      if (!byKind.has(kind)) byKind.set(kind, new Set());
      byKind.get(kind).add(id);
    }
    return (kind, id) => byKind.get(kind)?.has(id) ?? false;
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
