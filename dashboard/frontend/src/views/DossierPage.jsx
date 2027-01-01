// A match dossier (/dossiers/<its name>): what Agon wrote for « Prépare-moi Brest – Marseille », drawn from the figures it
// was written from (backend/assistant/src/dossier). A server component, outside the data providers as the assistant's page:
// the frame is in the reader's language, the dossier in its own. The absent players and the score are read at each visit.
import Link from "next/link";
import {
  ClubCrest,
  DossierFrame,
  Kickoff,
  PlayerAvatar,
  ShareDossier,
} from "../components/DossierLive.jsx";
import LegalShell from "../components/LegalShell.jsx";
import { LANGUAGE_META } from "../i18n/config.js";
import { loadServerDetails } from "../i18n/details-server.js";
import { dossierCopy, fill } from "../i18n/dossier-server.js";
import { firstOfMonth, joinedDe } from "../i18n/french-usage.js";
import { dossierNow } from "../server/dossier.js";
import { shareImageUrl } from "../server/share-image-address.js";
import { ASSISTANT_PATH, dossierPath } from "../services/assistant-path.js";
import { clubLabel } from "../services/club-names.js";
import s from "./DossierPage.module.css";

const SIDES = ["home", "away"];
const matchLink = (id) => `/matchs?${new URLSearchParams({ id })}`;

/** Numbers and days as the dossier's language writes them. */
function writerOf(lang) {
  const { locale } = LANGUAGE_META[lang];
  const number = (value, digits = 0) =>
    new Intl.NumberFormat(locale, {
      minimumFractionDigits: digits,
      maximumFractionDigits: digits,
    }).format(value);
  const day = (iso, options) =>
    firstOfMonth(
      new Intl.DateTimeFormat(locale, { ...options, timeZone: "UTC" }).format(
        new Date(`${String(iso).slice(0, 10)}T12:00:00Z`),
      ),
      locale,
    );
  return {
    locale,
    number,
    percent: (value) =>
      new Intl.NumberFormat(locale, { style: "percent" }).format(value / 100),
    longDay: (iso) =>
      day(iso, { day: "numeric", month: "long", year: "numeric" }),
    shortDay: (iso) => day(iso, { day: "numeric", month: "short" }),
    datedDay: (iso) =>
      day(iso, { day: "numeric", month: "short", year: "numeric" }),
  };
}

export function dossierMetadata({ id, lang, content }) {
  const { match, words } = content;
  const title = fill(dossierCopy(lang).title, {
    home: clubLabel(match.home.name),
    away: clubLabel(match.away.name),
  });
  const images = [shareImageUrl("match", match.id, match.season, lang)];
  return {
    title,
    description: words.lead ?? undefined,
    alternates: { canonical: dossierPath(id) },
    // Passed on by its link, not found by a search: the text is a model's.
    robots: { index: false },
    openGraph: {
      title,
      description: words.lead ?? undefined,
      type: "article",
      images,
    },
    twitter: { card: "summary_large_image", title, images },
  };
}

/** A line never breaks before « % » or a colon: the texts come with plain spaces, and with straight apostrophes. */
const bound = (text) =>
  text
    .replace(/ (?=[%:;?!»])|(?<=«) /g, "\u00a0")
    .replace(/(?<=\p{L})'(?=[\p{L}\d])/gu, "’");

function Section({ label, words, children }) {
  return (
    <section className={s.section}>
      <header>
        {words?.title ? <p className={s.label}>{label}</p> : null}
        <h2>{words?.title ? bound(words.title) : label}</h2>
        {words?.text ? <p className={s.text}>{bound(words.text)}</p> : null}
      </header>
      <div className={s.figure}>{children}</div>
    </section>
  );
}

function ClubName({ club }) {
  return (
    <h3 className={s.club}>
      <ClubCrest club={club} size={24} />
      {clubLabel(club.name)}
    </h3>
  );
}

function Forecast({ match, chances, copy, w }) {
  const parts = [
    ["home", fill(copy.win, { club: clubLabel(match.home.name) })],
    ["draw", copy.draw],
    ["away", fill(copy.win, { club: clubLabel(match.away.name) })],
  ];
  const share = (key) => ({ flexGrow: chances[key] });
  return (
    <>
      <p className={s.split} aria-hidden="true">
        {parts.map(([key]) => (
          <i key={key} data-side={key} style={share(key)} />
        ))}
      </p>
      <ul className={s.chances}>
        {parts.map(([key, label]) => (
          <li key={key} style={share(key)}>
            <b>{w.percent(chances[key])}</b>
            <span>{label}</span>
          </li>
        ))}
      </ul>
    </>
  );
}

/** A club's last matches, the oldest first: what it created over the line, what it gave away under it. */
function Results({ form, highest, copy, w }) {
  const bar = (value) => ({ height: `${(100 * value) / highest}%` });
  return (
    <ol className={s.results}>
      {[...form].reverse().map((m) => {
        const isMeasured = m.xgFor != null && m.xgAgainst != null;
        const xg = isMeasured
          ? `xG ${w.number(m.xgFor, 2)} – ${w.number(m.xgAgainst, 2)}`
          : copy.none;
        return (
          <li key={m.match} data-result={m.result}>
            <Link
              prefetch={false}
              href={matchLink(m.match)}
              title={[
                w.datedDay(m.date),
                m.competition,
                clubLabel(m.opponent.name),
                xg,
              ].join(" · ")}
            >
              <span className={s.over}>
                {isMeasured ? <i style={bar(m.xgFor)} /> : null}
              </span>
              <span className={s.under}>
                {isMeasured ? <i style={bar(m.xgAgainst)} /> : <em />}
              </span>
              <b>
                {m.for}–{m.against}
              </b>
              <ClubCrest club={m.opponent} size={24} />
              <span className="sr-only">
                {clubLabel(m.opponent.name)}, {xg}
              </span>
            </Link>
          </li>
        );
      })}
    </ol>
  );
}

/** The club's place, and the one its chances would have given it. */
function Place({ club, side, table, copy }) {
  const at = (place) => ({
    left: `${(100 * (place - 1)) / Math.max(1, table.clubs - 1)}%`,
  });
  return (
    <div className={s.place} data-side={side}>
      <span className={s.placeClub}>{clubLabel(club.name)}</span>
      <span className={s.track}>
        <b style={at(table.place)}>
          <span className="sr-only">{copy.place} : </span>
          {table.place}
        </b>
        {table.deserved != null ? (
          <i style={at(table.deserved)}>
            <span className="sr-only">{copy.deserved} : </span>
            {table.deserved}
          </i>
        ) : null}
      </span>
    </div>
  );
}

function Form({ match, sides, copy, w }) {
  const highest = Math.max(
    0.5,
    ...SIDES.flatMap((side) =>
      sides[side].form.flatMap((m) => [m.xgFor ?? 0, m.xgAgainst ?? 0]),
    ),
  );
  const isPartial = SIDES.some((side) =>
    sides[side].form.some((m) => m.xgFor == null),
  );
  const ranked = SIDES.filter((side) => sides[side].table?.place);
  return (
    <>
      <div className={s.pair}>
        {SIDES.map((side) =>
          sides[side].form.length ? (
            <div key={side} data-side={side}>
              <ClubName club={match[side]} />
              <Results
                form={sides[side].form}
                highest={highest}
                copy={copy}
                w={w}
              />
            </div>
          ) : null,
        )}
      </div>
      <ul className={s.legend}>
        <li data-key="over">{copy.created}</li>
        <li data-key="under">{copy.conceded}</li>
        {isPartial ? <li data-key="none">{copy.none}</li> : null}
      </ul>
      {ranked.length ? (
        <div className={s.places}>
          <h3>{copy.table}</h3>
          {ranked.map((side) => (
            <Place
              key={side}
              side={side}
              club={match[side]}
              table={sides[side].table}
              copy={copy}
            />
          ))}
          <p className={s.ends} aria-hidden="true">
            <span>1</span>
            <span>{sides[ranked[0]].table.clubs}</span>
          </p>
          <ul className={s.legend}>
            <li data-key="place">{copy.place}</li>
            <li data-key="deserved">{copy.deserved}</li>
          </ul>
        </div>
      ) : null}
    </>
  );
}

const PITCH = { length: 105, width: 68 };
/** The attacked half, its goal on top. */
function Pitch() {
  return (
    <g className={s.lines} aria-hidden="true">
      <path d="M0 52.5V0h68v52.5z" />
      <path d="M13.84 0v16.5h40.32V0M24.84 0v5.5h18.32V0" />
      <path d="M26.69 16.5a9.15 9.15 0 0 0 14.62 0M24.85 52.5a9.15 9.15 0 0 1 18.3 0" />
      <path className={s.goalLine} d="M30.34 0h7.32" />
    </g>
  );
}

function ShotMap({ club, side, shots, copy, w }) {
  const stats = [
    [w.number(shots.perMatch, 1), copy.perMatch],
    [w.number(shots.xgPerShot, 2), copy.quality],
    [w.number(shots.goals), copy.goals],
    [w.number(shots.xg, 1), copy.xg],
  ];
  // The goals last, over the others.
  const taken = [...shots.taken].sort((a, b) => a[3] - b[3]);
  return (
    <div data-side={side}>
      <ClubName club={club} />
      <svg
        className={s.pitch}
        viewBox="-1 -1 70 54.5"
        role="img"
        aria-label={stats.map((stat) => stat.join(" ")).join(", ")}
      >
        <Pitch />
        {taken.map(([x, y, xg, goal, player, match], index) => (
          <circle
            key={index}
            data-goal={goal ? "" : undefined}
            // y runs from right to left for the side that attacks.
            cx={((1 - y) * PITCH.width).toFixed(1)}
            cy={Math.min(52, (1 - x) * PITCH.length).toFixed(1)}
            r={(0.7 + 2.1 * Math.sqrt(xg)).toFixed(2)}
          >
            <title>
              {[
                shots.players[player],
                goal ? copy.goal : copy.shot,
                `xG ${w.number(xg, 2)}`,
                shots.matches[match] &&
                  fill(copy.against, {
                    opponent: clubLabel(shots.matches[match].opponent),
                  }),
              ]
                .filter(Boolean)
                .join(" · ")}
            </title>
          </circle>
        ))}
      </svg>
      <dl className={s.stats}>
        {stats.map(([value, label]) => (
          <div key={label}>
            <dt>{label}</dt>
            <dd>{value}</dd>
          </div>
        ))}
      </dl>
    </div>
  );
}

function Shots({ match, sides, copy, w }) {
  const shown = SIDES.filter((side) => sides[side].shots);
  const counts = shown.map((side) => sides[side].shots.matches.length);
  // One count when it is the same for both clubs, each its own otherwise.
  const count =
    new Set(counts).size === 1
      ? counts[0]
      : shown
          .map((side, i) => `${clubLabel(match[side].name)} ${counts[i]}`)
          .join(", ");
  return (
    <>
      <div className={s.pair}>
        {shown.map((side) => (
          <ShotMap
            key={side}
            side={side}
            club={match[side]}
            shots={sides[side].shots}
            copy={copy}
            w={w}
          />
        ))}
      </div>
      <ul className={s.legend}>
        <li data-key="goal">{copy.goal}</li>
        <li data-key="shot">{copy.shot}</li>
        <li>{copy.size}</li>
        <li>{fill(copy.last, { count })}</li>
      </ul>
    </>
  );
}

/** The figure a player was chosen for, then what they did this season. */
function Player({ player, copy, w }) {
  const [value, label] =
    player.reason === "creator" && player.toAssist != null
      ? [w.percent(player.toAssist), copy.toAssist]
      : player.reason === "scorer" && player.toScore != null
        ? [w.percent(player.toScore), copy.toScore]
        : player.grade != null
          ? [w.number(player.grade), copy.grade]
          : [null, null];
  return (
    <li>
      <PlayerAvatar player={player} size={48} />
      <div>
        <Link
          prefetch={false}
          href={`/joueurs?${new URLSearchParams({ id: player.id })}`}
        >
          {player.name}
        </Link>
        <p>
          <span>{fill(copy.goals, { count: player.goals })}</span>
          <span>{fill(copy.assists, { count: player.assists })}</span>
        </p>
      </div>
      {value ? (
        <p className={s.why}>
          <b>{value}</b>
          <span>{label}</span>
        </p>
      ) : null}
    </li>
  );
}

function Absent({ rows, copy, w }) {
  if (!rows) return <p className={s.none}>{copy.unread}</p>;
  if (!rows.length) return <p className={s.none}>{copy.none}</p>;
  const when = (row) =>
    row.isSuspension
      ? [
          row.left ? fill(copy.left, { count: row.left }) : null,
          row.isUnplaced ? copy.unplaced : row.competition,
        ]
      : [
          row.back
            ? fill(copy.back, { date: w.shortDay(row.back) })
            : copy.unknown,
        ];
  return (
    <ul className={s.people}>
      {rows.map((row) => (
        <li key={row.id}>
          <PlayerAvatar player={row} size={40} />
          <div>
            <Link
              prefetch={false}
              href={`/joueurs?${new URLSearchParams({ id: row.id })}`}
            >
              {row.name}
            </Link>
            <p>
              {[row.reason, ...when(row)].filter(Boolean).map((text) => (
                <span key={text}>{text}</span>
              ))}
            </p>
          </div>
        </li>
      ))}
    </ul>
  );
}

function Meetings({ match, meetings, copy, w }) {
  const winsOf = (side) =>
    joinedDe(fill(copy.wins, { club: clubLabel(match[side].name) }), w.locale);
  const tally = [
    ["home", meetings.home, winsOf("home")],
    ["draw", meetings.draws, copy.draws],
    ["away", meetings.away, winsOf("away")],
  ];
  return (
    <>
      <ul className={s.tally}>
        {tally.map(([key, count, label]) => (
          <li key={key} data-side={key}>
            <b>{count}</b>
            <span>{label}</span>
          </li>
        ))}
      </ul>
      <ol className={s.meetings}>
        {meetings.last.map((m) => {
          const gap =
            m.home - m.away || (m.homePenalties ?? 0) - (m.awayPenalties ?? 0);
          // A cup is named: its ground may be neutral, and its stake another.
          const note = [
            m.competition !== match.competition?.name && m.competition,
            m.homePenalties != null &&
              m.awayPenalties != null &&
              fill(copy.penalties, {
                score: `${m.homePenalties}–${m.awayPenalties}`,
              }),
          ]
            .filter(Boolean)
            .join(" · ");
          return (
            <li key={m.match}>
              <Link prefetch={false} href={matchLink(m.match)}>
                <span>{w.datedDay(m.date)}</span>
                <span data-won={gap > 0 ? "" : undefined}>
                  {clubLabel(m.homeName)}
                </span>
                <b>
                  {m.home}–{m.away}
                </b>
                <span data-won={gap < 0 ? "" : undefined}>
                  {clubLabel(m.awayName)}
                </span>
                {note ? <small>{note}</small> : null}
              </Link>
            </li>
          );
        })}
      </ol>
    </>
  );
}

export default async function DossierPage({ dossier, lang: readerLang }) {
  const { id, lang, madeAt, content } = dossier;
  const { match, chances, sides, meetings, words } = content;
  const copy = dossierCopy(lang);
  const w = writerOf(lang);
  const details = await loadServerDetails(lang);
  const now = await dossierNow(content, {
    lang,
    td: (key, values) => fill(details[key] ?? key, values ?? {}),
  });
  const names = {
    home: clubLabel(match.home.name),
    away: clubLabel(match.away.name),
  };
  const hasPlayers = SIDES.some((side) => sides[side].players.length);
  return (
    <LegalShell path={dossierPath(id)} lang={readerLang}>
      <DossierFrame
        className={s.dossier}
        lang={lang}
        home={match.home}
        away={match.away}
      >
        <header className={s.head}>
          <div className={s.bar}>
            <p className={s.teams}>
              <ClubCrest club={match.home} size={40} priority />
              <ClubCrest club={match.away} size={40} priority />
              <span>
                <strong>
                  {names.home} – {names.away}
                </strong>
                <span>{copy.kicker}</span>
              </span>
            </p>
            <ShareDossier
              className={s.share}
              title={fill(copy.title, names)}
              share={copy.share}
              copied={copy.copied}
            />
          </div>
          <h1 data-phone-title={`${names.home} – ${names.away}`}>
            {bound(words.title)}
          </h1>
          {words.lead ? <p className={s.lead}>{bound(words.lead)}</p> : null}
          <ul className={s.facts}>
            {now.score ? (
              <li>
                {copy.final}{" "}
                <strong>
                  {now.score.home}–{now.score.away}
                </strong>
              </li>
            ) : null}
            {match.competition?.name ? <li>{match.competition.name}</li> : null}
            <li>
              <Kickoff
                date={match.date}
                kickoff={match.kickoff}
                locale={w.locale}
              />
            </li>
            {match.stadium ? <li>{match.stadium}</li> : null}
            <li>{fill(copy.made, { date: w.longDay(madeAt) })}</li>
          </ul>
        </header>

        {chances ? (
          <Section label={copy.forecast.label} words={words.forecast}>
            <Forecast
              match={match}
              chances={chances}
              copy={copy.forecast}
              w={w}
            />
          </Section>
        ) : null}

        {SIDES.some((side) => sides[side].form.length) ? (
          <Section label={copy.form.label} words={words.form}>
            <Form match={match} sides={sides} copy={copy.form} w={w} />
          </Section>
        ) : null}

        {SIDES.some((side) => sides[side].shots) ? (
          <Section label={copy.shots.label} words={words.shots}>
            <Shots match={match} sides={sides} copy={copy.shots} w={w} />
          </Section>
        ) : null}

        {hasPlayers ? (
          <Section label={copy.players.label} words={words.players}>
            <div className={s.pair}>
              {SIDES.map((side) => (
                <div key={side} data-side={side}>
                  <ClubName club={match[side]} />
                  <ul className={s.people}>
                    {sides[side].players.map((player) => (
                      <Player
                        key={player.id}
                        player={player}
                        copy={copy.players}
                        w={w}
                      />
                    ))}
                  </ul>
                </div>
              ))}
            </div>
          </Section>
        ) : null}

        <Section
          label={copy.absent.label}
          words={{
            text: fill(copy.absent.today, { date: w.longDay(now.day) }),
          }}
        >
          <div className={s.pair}>
            {SIDES.map((side) => (
              <div key={side}>
                <ClubName club={match[side]} />
                <Absent rows={now.absent[side]} copy={copy.absent} w={w} />
              </div>
            ))}
          </div>
        </Section>

        {meetings?.last?.length ? (
          <Section
            label={copy.meetings.label}
            words={{
              text: fill(copy.meetings.played, { count: meetings.played }),
            }}
          >
            <Meetings
              match={match}
              meetings={meetings}
              copy={copy.meetings}
              w={w}
            />
          </Section>
        ) : null}

        <footer className={s.foot}>
          <p>{copy.note}</p>
          <nav>
            <Link prefetch={false} href={matchLink(match.id)}>
              {copy.match}
            </Link>
            <Link prefetch={false} href={ASSISTANT_PATH}>
              {copy.ask}
            </Link>
          </nav>
        </footer>
      </DossierFrame>
    </LegalShell>
  );
}
