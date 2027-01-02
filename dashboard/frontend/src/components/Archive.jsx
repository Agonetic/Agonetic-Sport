import "../competitions-pills.css";
import "../openfootball-history.css";
import React, { useEffect, useRef } from "react";
import BackLink from "./BackLink.jsx";
import Link from "next/link";
import { usePathname, useRouter, useSearchParams } from "next/navigation";
import { archiveIndex, archivePage } from "../services/catalog-client.js";
import {
  ARCHIVE_ASKED,
  ARCHIVE_ASKS,
  ARCHIVE_PAGE_SIZE,
  archiveQuery,
  archiveReadKey,
} from "../services/archive-read.js";
import { useFootballData } from "../hooks/FootballContext.jsx";
import useDebouncedValue from "../hooks/useDebouncedValue.js";
import {
  useHydrated,
  useStaticHydration,
  useStaticQuery,
} from "../hooks/useStaticRender.js";
import { archiveSeasons, goalSide } from "../services/archive.js";
import { regulationNote } from "../services/regulation-score.js";
import { useResource } from "../services/resources.js";
import { orderedCompetitions } from "../services/competition-selector.js";
import { publicPathname } from "../services/route-data.js";
import { AsyncState, Card, Empty, Pager, Skeleton } from "./UI.jsx";
import { CompetitionPicker } from "./CompetitionPicker.jsx";
import SeasonSelect from "./SeasonSelect.jsx";
import Icon from "./Icon.jsx";
import IfOld from "./IfOld.jsx";
import { useI18n } from "../i18n/I18nProvider.jsx";

function scoreText([home, away]) {
  return home === null || away === null || home === undefined
    ? "—"
    : `${home} – ${away}`;
}

function resultNotes(match) {
  const normal = regulationNote(
    match.score,
    match.extra_time,
    match.regulation,
  );
  return (normal ? [...match.notes, normal] : match.notes).join(" · ");
}

/** Match list: only matches with goal events link to their sub-page. */
export function ArchiveResults({
  rows,
  pagination,
  onPage,
  matchHref,
  onOpen,
}) {
  const { t, formatDate } = useI18n();
  if (!rows.length) return <Empty>{t("archives.emptySelection")}</Empty>;
  // § 82: one block a day, one line a match, the score in a pill; no table sliding sideways on a phone.
  const days = [];
  for (const match of rows) {
    const last = days[days.length - 1];
    if (last && last.date === match.date) last.matches.push(match);
    else days.push({ date: match.date, matches: [match] });
  }
  return (
    <>
      <div className="archive-days archive-results">
        {days.map((day, index) => (
          <section key={`${day.date}:${index}`} className="archive-day">
            <h2 className="archive-day-date">{formatDate(day.date)}</h2>
            <div className="archive-day-rows">
              {day.matches.map((match) => {
                const open = Boolean(
                  match.hasGoals || match.goalCount > 0 || match.goals?.length,
                );
                const notes = resultNotes(match);
                const score = (
                  <b className="archive-line-score-pill">
                    {scoreText(match.score)}
                  </b>
                );
                return (
                  <div
                    key={match.key}
                    className={
                      "archive-line " +
                      (open ? "archive-row-open" : "archive-row-closed")
                    }
                    data-archive-match={match.key}
                    onClick={open && onOpen ? () => onOpen(match) : undefined}
                  >
                    <span className="archive-line-competition">
                      {match.competition}
                      {match.dateNote && (
                        <small className="historical-score-note">
                          {t("archives.unverifiedDate")}
                        </small>
                      )}
                    </span>
                    <span className="archive-line-team archive-line-home">
                      {match.team1 || "—"}
                    </span>
                    <span className="archive-line-score archive-score">
                      {open ? (
                        <Link
                          href={matchHref(match)}
                          prefetch={false}
                          onClick={(event) => event.stopPropagation()}
                          aria-label={t("archives.goalsAria", {
                            home: match.team1,
                            away: match.team2,
                          })}
                        >
                          {score}
                        </Link>
                      ) : (
                        score
                      )}
                      {notes && (
                        <small className="historical-score-note">{notes}</small>
                      )}
                    </span>
                    <span className="archive-line-team archive-line-away">
                      {match.team2 || "—"}
                    </span>
                    <span className="archive-line-go" aria-hidden="true">
                      {open ? "›" : ""}
                    </span>
                  </div>
                );
              })}
            </div>
          </section>
        ))}
      </div>
      <Pager
        page={pagination.page}
        total={pagination.pages}
        onChange={onPage}
      />
    </>
  );
}

export function ArchiveHeading({ children }) {
  const { t } = useI18n();
  return (
    <>
      <h1 className="sr-only">{t("nav.archives")}</h1>
      {children && (
        <div className="page-heading archive-heading">{children}</div>
      )}
    </>
  );
}

/** Sub-page: the goals of one archived match. */
export function ArchiveMatchDetail({ match, backHref }) {
  const notes = resultNotes(match);
  const { t, formatDate } = useI18n();
  return (
    <Card
      className="archive-match"
      title={
        <span className="archive-match-title">
          <span>{match.competition}</span>
          <small>
            {formatDate(match.date)}
            {match.round ? ` · ${match.round}` : ""}
          </small>
        </span>
      }
      action={
        backHref && (
          <BackLink
            className="inline-link"
            href={backHref}
            label={t("archives.backToArchives")}
          />
        )
      }
    >
      <div className="archive-scoreboard">
        <strong className="archive-team archive-team-home">
          {match.team1}
        </strong>
        <span className="archive-scoreboard-score">
          {scoreText(match.score)}
        </span>
        <strong className="archive-team archive-team-away">
          {match.team2}
        </strong>
      </div>
      {notes && <p className="archive-match-notes">{notes}</p>}
      <ol className="archive-goals">
        {match.goals.map((goal, index) => {
          const side = goalSide(goal, match) || "unknown";
          return (
            <li key={index} className={`archive-goal archive-goal-${side}`}>
              <span className="archive-goal-minute">
                {goal.minute ? `${goal.minute}′` : "—"}
              </span>
              <span className="archive-goal-copy">
                <strong>{goal.player || t("archives.unknownScorer")}</strong>
                <small>{goal.team || "—"}</small>
              </span>
              <span className="archive-goal-score">
                {goal.score?.join(" – ") || "—"}
              </span>
            </li>
          );
        })}
      </ol>
    </Card>
  );
}

function SeasonArchive({
  seasons,
  entry,
  params,
  setParams,
  hrefWith,
  generation,
  indexState,
}) {
  const { t } = useI18n();
  const competition = params.get("ac") || "all";
  const query = params.get("aq") || "";
  const settledQuery = useDebouncedValue(query.trim());
  const searchPending = query.trim() !== settledQuery;
  const page = Math.max(1, Number(params.get("ap")) || 1);
  const matchKey = params.get("m");
  const router = useRouter();
  const readParams = {
    season: entry.id,
    ...(matchKey
      ? { match: matchKey }
      : { competition, q: settledQuery, page, limit: ARCHIVE_PAGE_SIZE }),
    version: params.get("av") || undefined,
  };
  const scope = archiveQuery(readParams);
  const readKey = archiveReadKey(generation, scope);
  const resource = useResource(
    readKey,
    async ({ signal }) => {
      try {
        return await archivePage(readParams, { signal });
      } catch (error) {
        if (matchKey && error.status === 409)
          return { data: { publicationChanged: true } };
        if (matchKey && error.status === 404) return { data: { match: null } };
        throw error;
      }
    },
    Boolean(matchKey) || !searchPending,
  );
  // A new publication can refresh the same page without erasing its last
  // complete result. Different filters/pages never inherit each other's rows.
  // Nor is it the list of an HTML too old to be shown: only its hydration sees that one.
  const previous = useRef(null);
  const hydrated = useHydrated();
  useEffect(() => {
    if (hydrated && resource.value)
      previous.current = { scope, value: resource.value };
  }, [hydrated, resource.value, scope]);
  const displayed =
    !resource.value && previous.current?.scope === scope
      ? {
          ...resource,
          value: previous.current.value,
          loading: false,
          refreshing: resource.loading,
          refreshError: resource.error,
          error: undefined,
        }
      : resource;
  const edition = displayed.value?.data;
  // These facets describe the whole edition, independently of search and pagination.
  const facetVersion = readParams.version || generation;
  const lastFacets = useRef(null);
  useEffect(() => {
    if (edition?.competitions)
      lastFacets.current = {
        version: facetVersion,
        competitions: edition.competitions,
      };
  }, [edition?.competitions, facetVersion]);
  const facets =
    edition?.competitions ||
    (lastFacets.current?.version === facetVersion
      ? lastFacets.current?.competitions
      : undefined);
  const version = displayed.value?.meta?.version;
  const matchHref = (match) => hrefWith({ m: match.key, av: version });
  if (matchKey)
    return (
      <>
        <ArchiveHeading />
        <AsyncState resource={displayed}>
          {(value) => {
            if (value.data.publicationChanged)
              return (
                <Card title={t("archives.updatedTitle")}>
                  <p>{t("archives.updatedText")}</p>
                  <BackLink
                    className="inline-link"
                    href={hrefWith({ m: null, av: null })}
                    label={t("archives.backToArchives")}
                  />
                </Card>
              );
            const match = value.data.match;
            return match?.goals?.length ? (
              <ArchiveMatchDetail
                match={match}
                backHref={hrefWith({ m: null })}
              />
            ) : (
              <Card title={t("archives.matchNotFound")}>
                <Empty>{t("archives.noArchivedGoals")}</Empty>
                <Link
                  prefetch={false}
                  className="inline-link"
                  href={hrefWith({ m: null })}
                >
                  ← {t("archives.backToArchives")}
                </Link>
              </Card>
            );
          }}
        </AsyncState>
      </>
    );
  const competitions = facets ? orderedCompetitions(facets) : [];
  return (
    <>
      <ArchiveHeading>
        <div className="archive-tools">
          <div className="home-settings archive-bar">
            <SeasonSelect
              bare
              label={t("archives.seasonAria")}
              value={entry.id}
              seasons={seasons.map(({ id }) => id)}
              disabled={Boolean(indexState && !indexState.value)}
              onChange={(season) =>
                setParams({
                  as: season.replace("/", "-"),
                  ac: null,
                  ap: null,
                  av: null,
                })
              }
            />
            <CompetitionPicker
              bare
              label={t("archives.competitionAria")}
              value={competition}
              competitions={competitions}
              disabled={!facets}
              onChange={(id) => setParams({ ac: id, ap: null, av: null })}
            />
          </div>
          <label className="home-settings-search archive-search">
            <Icon name="search" />
            <input
              type="search"
              aria-label={t("archives.searchAria")}
              placeholder={t("archives.searchPlaceholder")}
              value={query}
              maxLength={100}
              onChange={(event) =>
                setParams({ aq: event.target.value, ap: null, av: null })
              }
            />
          </label>
        </div>
      </ArchiveHeading>
      <div className="archive-card">
        {indexState?.error && (
          <p role="status" className="notice notice-warning">
            {t("archives.seasonsUnavailable")}{" "}
            <button onClick={indexState.retry}>{t("errors.retry")}</button>
          </p>
        )}
        <div
          aria-busy={searchPending || displayed.refreshing || displayed.loading}
        >
          <AsyncState resource={displayed}>
            {(value) => (
              <>
                {/* The list the page's HTML brings, for the address that asks for it. */}
                <IfOld resource={readKey} asks={ARCHIVE_ASKED}>
                  <Skeleton />
                </IfOld>
                <ArchiveResults
                  rows={value.data.matches}
                  pagination={value.pagination}
                  onPage={(next) =>
                    setParams({
                      ap: next > 1 ? String(next) : null,
                      av: value.meta.version,
                    })
                  }
                  matchHref={matchHref}
                  onOpen={(match) =>
                    router.push(matchHref(match), { scroll: true })
                  }
                />
              </>
            )}
          </AsyncState>
        </div>
      </div>
    </>
  );
}

export default function Archive() {
  const f = useFootballData();
  const { t } = useI18n();
  const pathname = publicPathname(usePathname());
  // The page is static: it hydrates as its HTML was made, without the address's query (GH #439).
  const address = useSearchParams();
  const params = useStaticQuery(address);
  // An address that asks for another list then starts on its own, with nothing kept of the one the HTML brought.
  const replaced =
    useStaticHydration() && ARCHIVE_ASKS.some((name) => address.get(name));
  const keyOf = (entry) => (replaced ? "html" : entry.id);
  const generation =
    f?.manifest?.publicationVersion ||
    f?.manifest?.scouting?.sourceDigest ||
    "";
  const requestedEdition = (params.get("as") || "").replace("-", "/");
  const directEdition = /^\d{4}(?:\/\d{4})?$/.test(requestedEdition);
  const indexes = useResource(
    `archive:indexes:${generation}`,
    async ({ signal }) => {
      const [results, goals] = await Promise.all([
        archiveIndex("results", { signal }),
        archiveIndex("goals", { signal }),
      ]);
      return archiveSeasons(results, goals);
    },
    // An explicit match detail has no season selector. Its publication-pinned
    // detail read already identifies the edition and needs no catalogue boot.
    !(directEdition && params.get("m")),
  );
  const previousIndexes = useRef(null);
  useEffect(() => {
    if (indexes.value) previousIndexes.current = indexes.value;
  }, [indexes.value]);
  const displayedIndexes =
    !indexes.value && previousIndexes.current
      ? {
          ...indexes,
          value: previousIndexes.current,
          loading: false,
          error: undefined,
        }
      : indexes;
  const hrefWith = (changes) => {
    const next = new URLSearchParams(params.toString());
    for (const [key, value] of Object.entries(changes))
      if (value === null || value === undefined || value === "")
        next.delete(key);
      else next.set(key, value);
    const text = next.toString();
    return text ? `${pathname}?${text}` : pathname;
  };
  // These filters are entirely client-owned. The supported History API keeps
  // useSearchParams in sync without fetching an RSC route on every keystroke.
  const setParams = (changes) =>
    window.history.replaceState(null, "", hrefWith(changes));
  if (directEdition) {
    const available = displayedIndexes.value || [];
    const known = available.find((item) => item.id === requestedEdition);
    const entry = known || { id: requestedEdition };
    // The bounded reader resolves existence and freshness itself. Start it in
    // parallel with selector metadata; a slow/failed index must not block a
    // directly linked edition or silently redirect it to another season.
    return (
      <SeasonArchive
        key={keyOf(entry)}
        seasons={known ? available : [entry, ...available]}
        entry={entry}
        params={params}
        setParams={setParams}
        hrefWith={hrefWith}
        generation={generation}
        indexState={displayedIndexes}
      />
    );
  }
  return (
    <AsyncState
      resource={displayedIndexes}
      loading={
        <>
          <ArchiveHeading />
          <Skeleton />
        </>
      }
    >
      {(seasons) => {
        if (!seasons.length)
          return (
            <>
              <ArchiveHeading />
              <Empty>{t("archives.noArchives")}</Empty>
            </>
          );
        const id = (params.get("as") || "").replace("-", "/");
        const entry = seasons.find((item) => item.id === id) || seasons[0];
        return (
          <SeasonArchive
            key={keyOf(entry)}
            seasons={seasons}
            entry={entry}
            params={params}
            setParams={setParams}
            hrefWith={hrefWith}
            generation={generation}
          />
        );
      }}
    </AsyncState>
  );
}
