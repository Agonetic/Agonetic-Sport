"use client";
import React, { useId } from "react";
import { useChoiceMenu } from "../hooks/useChoiceMenu.js";
import { ChevronDown, Globe } from "lucide-react";
import { LANGUAGE_META, SUPPORTED_LANGUAGES } from "../i18n/config.js";
import { useI18n } from "../i18n/I18nProvider.jsx";

/**
 * Site-wide language switcher (#111 / VI-62).
 * - variant="footer": sits in SiteFooter's Informations column (below Cookies), popover opens upwards.
 * - variant="account": sits in /compte#parametres Langue row (matching CountryChoice), popover opens downwards.
 */
export default function LanguagePicker({ variant = "footer", id }) {
  const { lang, meta, t, setLanguage } = useI18n();
  const { open, root, button, panel, toggle, choose } =
    useChoiceMenu(setLanguage);
  const fallbackId = useId();
  const menuId = `${id || fallbackId}-menu`;
  const isFooter = variant === "footer";

  return (
    <div className={`lang-picker lang-picker-${variant}`} ref={root}>
      <button
        type="button"
        ref={button}
        id={id}
        className={
          isFooter
            ? "lang-trigger lang-trigger-footer"
            : "lang-trigger lang-trigger-account"
        }
        aria-haspopup="menu"
        aria-expanded={open}
        aria-controls={open ? menuId : undefined}
        aria-label={`${t("footer.language")} : ${meta.native}`}
        data-language-picker={variant}
        data-lang={lang}
        onClick={toggle}
      >
        {isFooter && <Globe size={14} strokeWidth={1.7} aria-hidden="true" />}
        <span>{meta.native}</span>
        <ChevronDown
          className="lang-caret"
          size={13}
          strokeWidth={1.8}
          aria-hidden="true"
        />
      </button>
      {open && (
        <div
          id={menuId}
          ref={panel}
          className={`lang-popover ${isFooter ? "lang-popover-up" : "lang-popover-down"}`}
          role="menu"
          aria-label={t("footer.language")}
        >
          {SUPPORTED_LANGUAGES.map((code) => {
            const item = LANGUAGE_META[code];
            return (
              <button
                key={code}
                type="button"
                role="menuitemradio"
                aria-checked={code === lang}
                data-lang-option={code}
                className="lang-option"
                onClick={() => choose(code)}
              >
                <span>{item.native}</span>
                <span className="lang-code">{code}</span>
              </button>
            );
          })}
        </div>
      )}
    </div>
  );
}
