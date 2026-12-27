"use client";
import BackLink from "../components/BackLink.jsx";
import React from "react";
import Layout from "../components/Layout.jsx";
import Archive from "../components/Archive.jsx";
import ArchiveAttribution from "../components/ArchiveAttribution.jsx";
import { useFootballData } from "../hooks/FootballContext.jsx";
import { useItemTop } from "../hooks/useItemTop.js";
import { useI18n } from "../i18n/I18nProvider.jsx";

export default function ArchivesPage() {
  const f = useFootballData();
  const { t } = useI18n();
  useItemTop();
  return (
    <Layout
      path="/archives/"
      title={t("nav.archives")}
      hideHeading
      className="archives-page"
    >
      <BackLink
        className="inline-link competition-back"
        href={f.href("/competitions/")}
        label={t("nav.competitions")}
      />
      <Archive />
      <ArchiveAttribution />
    </Layout>
  );
}
