"use client";
// The ball on a match's Board (Plus): its path drawn over the pitch, and each goal's move to play again.
import { memo } from "react";
import { ballAt, trailOf } from "../services/ball-track.js";
import { minuteOf } from "../services/match-clock.js";
import { Media } from "./UI.jsx";
import { lastName } from "./HomeCommon.jsx";
import s from "./MatchBoard.module.css";

/** The move under way: its last legs, fading, and the ball. */
export function BallLayer({ track, now, tall }) {
  const ball = ballAt(track, now);
  if (!ball) return null;
  const turn = (p) => (tall ? { x: p.y, y: 105 - p.x } : p);
  const trail = trailOf(track, ball.i);
  const at = turn(ball);
  return (
    <svg
      viewBox={tall ? "0 0 68 105" : "0 0 105 68"}
      className={s.ballLayer}
      data-side={ball.leg.side}
      aria-hidden="true"
    >
      {trail.map((leg, i) => {
        const from = turn(leg.from),
          to = leg === ball.leg ? at : turn(leg.to);
        return (
          <line
            key={leg.at}
            data-run={leg.kind === "run" || undefined}
            data-shot={leg.kind === "shot" || undefined}
            x1={from.x}
            y1={from.y}
            x2={to.x}
            y2={to.y}
            style={{ opacity: (i + 1) / trail.length }}
          />
        );
      })}
      <circle className={s.glow} cx={at.x} cy={at.y} r="2.6" />
      <circle className={s.theBall} cx={at.x} cy={at.y} r="1.05" />
    </svg>
  );
}

const PITCH =
  "M.2.2H104.8V67.8H.2ZM52.5 0V68M0 13.84H16.5V54.16H0M105 13.84H88.5V54.16H105M99.5 24.84H105M99.5 43.16H105M99.5 24.84V43.16M5.5 24.84V43.16M0 24.84H5.5M0 43.16H5.5";

function Move({ move, match, number, w, photo, onPlay }) {
  const { row, side, legs } = move;
  const team = match[side];
  const shot = legs.at(-1);
  return (
    <button
      type="button"
      className={s.move}
      data-side={side}
      onClick={() => onPlay(move)}
    >
      <svg viewBox="0 0 105 68" aria-hidden="true">
        <rect width="105" height="68" className={s.moveGrass} />
        <path className={s.moveLines} d={PITCH} />
        {legs.map((leg) => (
          <line
            key={leg.at}
            data-run={leg.kind === "run" || undefined}
            data-shot={leg === shot || undefined}
            x1={leg.from.x}
            y1={leg.from.y}
            x2={leg.to.x}
            y2={leg.to.y}
          />
        ))}
        {legs
          .filter((leg) => leg.kind !== "run")
          .map((leg) => (
            <circle
              key={leg.at}
              data-shot={leg === shot || undefined}
              cx={leg.from.x}
              cy={leg.from.y}
              r={leg === shot ? 2.1 : 1.2}
            />
          ))}
      </svg>
      <span className={s.moveWho}>
        <Media
          kind="player"
          size={40}
          url={photo(row.playerId)}
          name={row.player}
        />
        <span>
          <strong>{lastName(row.player) || "—"}</strong>
          <small>
            <Media
              url={team.imageUrl}
              name={team.name}
              size={16}
              className="crest"
            />
            {minuteOf(row)}′ · {row.score}
          </small>
        </span>
      </span>
      <dl>
        <div>
          <dt>{w("passCount")}</dt>
          <dd>{number(move.passes)}</dd>
        </div>
        <div>
          <dt>{w("seconds")}</dt>
          <dd>{number(move.seconds)}</dd>
        </div>
      </dl>
    </button>
  );
}

/** One card a goal, in order. A click plays the move on the pitch. */
export const GoalMoves = memo(function GoalMoves({ moves, ...rest }) {
  return (
    <div className={s.moves}>
      {moves.map((move) => (
        <Move key={move.id} move={move} {...rest} />
      ))}
    </div>
  );
});
