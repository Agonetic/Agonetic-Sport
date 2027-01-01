"use client";
import React, { useMemo } from "react";
import { useChoiceMenu } from "../hooks/useChoiceMenu.js";
import Icon from "./Icon.jsx";
import NationalFlag from "./NationalFlag.jsx";
import {
  countryFlag,
  homeCountryName,
  HOME_COUNTRY_NONE,
} from "../services/home-country.js";
import { useI18n } from "../i18n/I18nProvider.jsx";
import { localizeCountry } from "../i18n/countries.js";

/** Account country setting. An empty choice follows detection, unlike “no country”. */
export default function HomeCountryMenu({
  country,
  choice = "",
  countries,
  onChoose,
  id,
}) {
  const { t, lang, locale } = useI18n();
  const { open, root, button, panel, toggle, choose } = useChoiceMenu(onChoose);
  const automatic = !choice,
    countryDisplay = (code, fallback) => {
      if (!code) return fallback || "";
      if (lang === "fr") return fallback || homeCountryName(code);
      const localized = localizeCountry(code, lang);
      return localized && localized !== code
        ? localized
        : fallback || homeCountryName(code);
    },
    name = country
      ? countryDisplay(country)
      : automatic
        ? t("account.countryAuto")
        : t("shared.noCountry");
  const sortedCountries = useMemo(() => {
    const items = countries.map((c) => ({
      ...c,
      localizedName: countryDisplay(c.code, c.name),
    }));
    if (lang !== "fr") {
      const collator = new Intl.Collator(locale, { sensitivity: "base" });
      items.sort((a, b) => collator.compare(a.localizedName, b.localizedName));
    }
    return items;
  }, [countries, lang, locale]);
  return (
    <div className="home-country-picker" ref={root}>
      <button
        type="button"
        ref={button}
        id={id}
        className="filter-input-wrap home-country-button"
        aria-haspopup="menu"
        aria-expanded={open}
        aria-label={t("shared.countryAria", { name })}
        onClick={toggle}
      >
        {country && <NationalFlag code={countryFlag(country)} name={name} />}
        <span>{name}</span>
        <Icon name="chevron" className="select-chevron" />
      </button>
      {open && (
        <div
          className="nav-menu-panel home-country-menu"
          role="menu"
          aria-label={t("account.country")}
          ref={panel}
        >
          <div className="nav-menu-list">
            <button
              type="button"
              role="menuitemradio"
              aria-checked={automatic}
              className="nav-menu-item home-country-auto"
              onClick={() => choose("")}
            >
              <span>{t("account.countryAuto")}</span>
            </button>
            {sortedCountries.map((c) => (
              <button
                key={c.code}
                type="button"
                role="menuitemradio"
                aria-checked={c.code === country}
                className="nav-menu-item"
                onClick={() => choose(c.code)}
              >
                <NationalFlag code={c.flag} name={c.localizedName} />
                <span>{c.localizedName}</span>
              </button>
            ))}
            <button
              type="button"
              role="menuitemradio"
              aria-checked={!country && choice === HOME_COUNTRY_NONE}
              className="nav-menu-item home-country-none"
              onClick={() => choose(HOME_COUNTRY_NONE)}
            >
              <span>{t("shared.noCountry")}</span>
            </button>
          </div>
        </div>
      )}
    </div>
  );
}
