"use client";
// Beside « Créer un compte » (docs/COMPTES_SITE.md, section 13): the choice of a club and what its season looks like.
import { useMemo, useState } from "react";
import { Search } from "lucide-react";
import { formatOrdinal, pluralKey } from "../i18n/engine.js";
import { useI18n } from "../i18n/I18nProvider.jsx";
import useCrestColours from "../hooks/useCrestColours.js";
import {
  useClubSeason,
  useSuggestions,
  useUpcoming,
} from "../hooks/useFollowed.js";
import { fmt, percent } from "../services/format.js";
import { outlookOf } from "../services/followed.js";
import { clubLabel } from "./HomeCommon.jsx";
import { ClubCrest, Missing } from "./UI.jsx";

const SHOWN = 20;

function ClubList({ onPick }) {
  const { t } = useI18n();
  const [query, setQuery] = useState("");
  const read = useSuggestions("clubs", query);
  const clubs = read.value;
  return (
    <div className="scene scene-clubs">
      <h2>{t("signin.yourClub")}</h2>
      <label className="scene-search">
        <Search size={16} aria-hidden="true" />
        <input
          type="search"
          disabled={!onPick}
          value={query}
          placeholder={t("signin.searchClub")}
          aria-label={t("signin.searchClub")}
          onChange={(event) => setQuery(event.target.value)}
        />
      </label>
      <div className="scene-grid">
        {(clubs || []).slice(0, SHOWN).map((club) => (
          <button
            type="button"
            key={club.id}
            data-club={club.id}
            disabled={!onPick}
            onClick={() => onPick({ ...club, label: clubLabel(club.name) })}
          >
            <ClubCrest club={club} />
            <span>{clubLabel(club.name)}</span>
          </button>
        ))}
        {clubs?.length === 0 && <p>{t("signin.noClub")}</p>}
        {!clubs && read.error && <Missing read={read} />}
      </div>
    </div>
  );
}

function ClubPreview({ club, onPick }) {
  const { t, formatDate } = useI18n();
  const { figures, settled } = useClubSeason(club.id);
  const ids = useMemo(() => [club.id], [club.id]);
  const upcoming = useUpcoming(ids);
  const colours = useCrestColours(club, null, { charts: false });
  const outlook = outlookOf(figures);
  const top = Math.max(...(figures?.places || [1]));
  // The league's calendar when it is known, else whatever match comes next (V5).
  const next = (
    figures?.next.length
      ? figures.next.map((m) => ({
          ...m,
          opponent: { ...m.opponent, imageUrl: m.opponent.image_url },
        }))
      : upcoming.matches.map((m) => ({
          id: m.id,
          date: new Date(m.time).toISOString(),
          opponent: m.home.own ? m.away : m.home,
          home: m.home.own,
          shares: m.chances && [
            m.chances[m.home.own ? "home" : "away"],
            m.chances.draw,
            m.chances[m.home.own ? "away" : "home"],
          ],
        }))
  ).slice(0, 3);
  return (
    <div className="scene scene-club" style={colours} data-settled={settled}>
      <ClubCrest club={club} className="crest scene-mark" />
      <header>
        <ClubCrest club={club} />
        <div>
          <h2>{clubLabel(club.name)}</h2>
          {figures?.rank != null ? (
            <p>
              {t(pluralKey("follow.standing", figures.points), {
                rank: formatOrdinal(figures.rank),
                points: figures.points,
              })}
            </p>
          ) : (
            !settled && <p aria-hidden="true">{"\u00a0"}</p>
          )}
        </div>
        <button type="button" disabled={!onPick} onClick={() => onPick(null)}>
          {t("signin.changeClub")}
        </button>
      </header>
      {/* On a phone the form is below: it does not move when the figures arrive. */}
      {!outlook && !figures?.place && !settled && (
        <dl className="scene-held" aria-hidden="true">
          <div>
            <dt>
              {"\u00a0"}
              <br />
              {"\u00a0"}
            </dt>
            <dd>{"\u00a0"}</dd>
          </div>
        </dl>
      )}
      {(outlook || figures?.place) && (
        <dl>
          {outlook ? (
            <div>
              <dt>{t(`follow.${outlook.kind}`)}</dt>
              <dd>{percent(outlook.chance)}</dd>
            </div>
          ) : (
            <div>
              <dt>{t("follow.finalPlace")}</dt>
              <dd>{formatOrdinal(figures.place)}</dd>
            </div>
          )}
          {figures.projected != null && (
            <div>
              <dt>{t("follow.projected")}</dt>
              <dd>{fmt(figures.projected, 0)}</dd>
            </div>
          )}
          {next[0]?.shares && (
            <div>
              <dt>
                {t("follow.winAgainst", {
                  team: clubLabel(next[0].opponent.name),
                })}
              </dt>
              <dd>{percent(next[0].shares[0])}</dd>
            </div>
          )}
        </dl>
      )}
      {figures?.places && (
        <section className="scene-places">
          <h3>{t("follow.finalPlace")}</h3>
          <ol>
            {figures.places.map((p, i) => (
              <li key={i} data-now={i + 1 === figures.rank || undefined}>
                {p >= 0.05 && <b>{fmt(100 * p, 0)}</b>}
                <i style={{ height: `${(82 * p) / top}%` }} />
                <span>{i + 1}</span>
              </li>
            ))}
          </ol>
        </section>
      )}
      {next.length > 0 && (
        <section className="scene-next">
          <h3>{t("follow.nextMatches")}</h3>
          {next.map((m) => (
            <div key={m.id}>
              <time dateTime={m.date}>
                {formatDate(m.date, { day: "numeric", month: "short" })}
              </time>
              <span>
                <ClubCrest club={m.opponent} />
                {clubLabel(m.opponent.name)}
                <small>{t(m.home ? "follow.home" : "follow.away")}</small>
              </span>
              {m.shares && (
                <>
                  <span className="scene-bar" aria-hidden="true">
                    {m.shares.map((p, i) => (
                      <i key={i} style={{ flex: p }} />
                    ))}
                  </span>
                  <b>{percent(m.shares[0])}</b>
                </>
              )}
            </div>
          ))}
        </section>
      )}
    </div>
  );
}

export default function ClubChoice({ club, onPick }) {
  return club ? (
    <ClubPreview key={club.id} club={club} onPick={onPick} />
  ) : (
    <ClubList onPick={onPick} />
  );
}
