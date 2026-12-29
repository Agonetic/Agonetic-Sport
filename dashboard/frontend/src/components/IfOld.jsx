"use client";
import React from "react";
import { useHydrated } from "../hooks/useStaticRender.js";
import { useResourceBootstrap } from "../services/resource-bootstrap.js";

/**
 * Runs in the page's HTML, before what follows it is drawn. `name`: for that place alone, and the one element after it.
 * `over`: that element keeps its place, unseen, under the skeleton: nothing moves when it is shown.
 */
export const ifOldScript = (
  until,
  { name = "", asks = "location.hash[1]", over = false } = {},
) => {
  const old = `.if-old${name && `-${name}`}`;
  const style = `${old}{display:${over ? "flow-root!important;height:0" : "block!important"}}${old}${name ? "+" : "~"}*{${over ? "visibility:hidden" : "display:none"}!important}`;
  return `if(${[asks, until && `Date.now()>${until}`].filter(Boolean).join("||")})document.head.insertAdjacentHTML("beforeend","<style>${style}</style>")`;
};

/**
 * Before the page's code, `children` (its skeleton) in the place of what follows: when the HTML is too old to show it
 * (`resourceUntil`, server/shown-until.js), or when the address asks for another view of it (#scatter). Then the read's own state does (services/resources.js).
 *
 * `name`: a place of its own in the page, whose next element alone gives way. `asks`: what says, in the browser, that the
 * address asks for another view ("": nothing does). `over`: see ifOldScript.
 */
export default function IfOld({ resource, name, asks, over, children }) {
  const until = useResourceBootstrap()?.resourceUntil?.[resource];
  if (useHydrated() || !(until || asks)) return null;
  return (
    <div
      className={`if-old${name ? `-${name}` : ""}`}
      style={{ display: "none" }}
    >
      {children}
      {/* In the server's HTML only: a script React renders itself never runs. */}
      <div
        hidden
        suppressHydrationWarning
        dangerouslySetInnerHTML={{
          __html:
            typeof window === "undefined"
              ? `<script>${ifOldScript(until, { name, asks, over })}</script>`
              : "",
        }}
      />
    </div>
  );
}
