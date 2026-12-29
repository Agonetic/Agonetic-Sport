"use client";
import React, { useEffect, useState } from "react";
import Apart from "./Apart.jsx";
import { Skeleton } from "./UI.jsx";
import { useHydrated } from "../hooks/useStaticRender.js";
import { codeOf, part } from "../services/part-code.js";
// The server draws the view before its code is there: its style comes with the page.
import "./MatchLive.module.css";

const loadMatchLive = codeOf(() => import("./MatchLive.jsx"));
const MatchLive = part(loadMatchLive);
const EMPTY = { __html: "" };

/**
 * « Direct », its code in a file of its own. The page's HTML may hold the view (server/live-match.js): React leaves it as
 * it is until that file has come, whatever changes meanwhile, then draws its own in its place. A boundary would go back
 * to its skeleton at the first change (LV-4).
 */
export default function LiveView(props) {
  const hydrated = useHydrated();
  const [drawn, setDrawn] = useState(!hydrated);
  useEffect(() => {
    if (!drawn) return undefined;
    let on = true;
    const own = () => on && setDrawn(false);
    loadMatchLive().then(own, own);
    return () => {
      on = false;
    };
  }, [drawn]);
  if (!drawn)
    return (
      <Apart
        code={loadMatchLive}
        fallback={<Skeleton data-page-loading="" kind="block" lines={4} />}
      >
        <MatchLive {...props} />
      </Apart>
    );
  return typeof window === "undefined" ? (
    <div>
      <MatchLive {...props} inHtml />
    </div>
  ) : (
    <div suppressHydrationWarning dangerouslySetInnerHTML={EMPTY} />
  );
}
