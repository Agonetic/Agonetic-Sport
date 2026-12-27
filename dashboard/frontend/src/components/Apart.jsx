"use client";
import React, { startTransition, Suspense, useEffect, useState } from "react";
import { coming } from "../services/part-code.js";

/** Beside the skeleton, so there only while something is waited for: never for a part of the page's HTML, nor for one
 * drawn at once. A transition, like the draw that React makes by itself: a tap or a letter typed meanwhile goes first. */
function Waited({ code, draw }) {
  useEffect(() => {
    let on = true;
    coming(code)?.then(
      () => on && startTransition(() => draw((turn) => turn + 1)),
      () => {},
    );
    return () => {
      on = false;
    };
  }, [code, draw]);
  return null;
}

/** `<Suspense>` for a part of `code` (services/part-code.js): it is drawn as soon as its code has come. What the boundary
 * draws again by itself waits until its skeleton has been there for 300 ms; a draw asked for from here does not. */
export default function Apart({ code, fallback, children }) {
  const [, draw] = useState(0);
  return (
    <Suspense
      fallback={
        <>
          <Waited code={code} draw={draw} />
          {fallback}
        </>
      }
    >
      {children}
    </Suspense>
  );
}
