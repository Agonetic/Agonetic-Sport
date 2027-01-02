"use client";
// The frame of an analysis tool: its question, then the tool once its texts are there.
import React from "react";
import { useI18n } from "../i18n/I18nProvider.jsx";
import { useTools } from "../i18n/tools.js";
import { Analysis, ToolFailed, ToolStyles } from "./analysis-kit.jsx";
import { Skeleton } from "./UI.jsx";

export { ToolFailed, ToolStyles };

/** What a tool concludes: the moment it speaks of (`when`), the answer in a few words, then what it rests on. */
export const Verdict = ({ when, title, tools, children }) => (
  <div className="tool-verdict" role="status">
    <div>
      {when && <small>{when}</small>}
      <strong>{title}</strong>
      <p>{children}</p>
    </div>
    {tools}
  </div>
);

export default function ToolView({ name, nav, teams, children }) {
  const { t } = useI18n();
  const { tl, ready, failed, retry } = useTools();
  return (
    <Analysis data-tool={name} teams={teams}>
      <ToolStyles />
      {nav}
      {ready ? (
        <>
          <h2 className="tool-ask">{tl(`ask.${name}`)}</h2>
          {children}
        </>
      ) : failed ? (
        <ToolFailed onRetry={retry} />
      ) : (
        <Skeleton label={t("ui.loading")} lines={10} />
      )}
    </Analysis>
  );
}
