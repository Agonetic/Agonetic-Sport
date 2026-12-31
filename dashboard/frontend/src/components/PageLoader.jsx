"use client";
import React from "react";
import DotLoader from "./DotLoader.jsx";
import styles from "./PageLoader.module.css";
import { useI18n } from "../i18n/I18nProvider.jsx";

export default function PageLoader() {
  const { t } = useI18n();
  return (
    <div className={styles.loader} data-page-loader="">
      <DotLoader orbit />
      <span role="status" className={styles.status}>
        {t("ui.loading")}
      </span>
    </div>
  );
}
