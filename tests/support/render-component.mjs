// Compiles one site component with its imports replaced by stubs (the repo's render-test pattern, shared by the
// preference render tests). Any import not stubbed fails loudly.
import fs from "node:fs/promises";
import path from "node:path";
import vm from "node:vm";
import { createRequire } from "node:module";
import { fileURLToPath } from "node:url";
import * as i18nConfig from "../../dashboard/frontend/src/i18n/config.js";
const { DEFAULT_LANGUAGE, LANGUAGE_META, localeOf } = i18nConfig;
import * as i18nEngine from "../../dashboard/frontend/src/i18n/engine.js";
import * as i18nCountries from "../../dashboard/frontend/src/i18n/countries.js";
import * as i18nDomain from "../../dashboard/frontend/src/i18n/domain.js";
import * as i18nCardsServer from "../../dashboard/frontend/src/i18n/cards-server.js";
import * as i18nLegalServer from "../../dashboard/frontend/src/i18n/legal-server.js";
import * as i18nDetailsClient from "../../dashboard/frontend/src/i18n/details-client.js";
import * as i18nFormatters from "../../dashboard/frontend/src/i18n/formatters.js";
import * as brandConfig from "../../dashboard/frontend/src/brand-config.js";
import detailsFr from "../../dashboard/frontend/src/i18n/details-fr.js";
// GH #439: the real module (it only needs React): outside a static page it passes the query and the time through.
import * as staticRender from "../../dashboard/frontend/src/hooks/useStaticRender.js";
import * as partCode from "../../dashboard/frontend/src/services/part-code.js";
import frMessages from "../../dashboard/frontend/src/i18n/messages/fr.js";
import { compileSource } from "./compile.mjs";

const glossaryClientStub = Object.freeze({
  useGlossary: () => null,
  loadGlossary: async () => null,
});

export const root = path.resolve(path.dirname(fileURLToPath(import.meta.url)), "../..");
const requireLocal = createRequire(path.join(root, "dashboard/package.json"));
export const React = requireLocal("react");
export const { renderToStaticMarkup } = requireLocal("react-dom/server");

export const defaultI18nContext = Object.freeze({
  lang: DEFAULT_LANGUAGE,
  locale: localeOf(DEFAULT_LANGUAGE),
  meta: LANGUAGE_META[DEFAULT_LANGUAGE],
  messages: frMessages,
  details: detailsFr,
  loading: false,
  t: (key, vars) => i18nEngine.translate(frMessages, key, vars),
  td: (key, vars) => i18nDetailsClient.translateDetail(detailsFr, key, vars),
  setLanguage: async () => {},
  formatNumber: (value, options) => i18nEngine.formatLocaleNumber(value, DEFAULT_LANGUAGE, options),
  formatDate: (value, options) => i18nEngine.formatLocaleDate(value, DEFAULT_LANGUAGE, options),
  formatRegion: (iso2) => i18nEngine.formatRegionName(iso2, DEFAULT_LANGUAGE),
});

export const defaultI18nStub = Object.freeze({
  useI18n: () => defaultI18nContext,
  I18nProvider: ({ children }) => children,
});

/** Resolves any `../i18n/*` or `./i18n/*` import for isolated Babel render tests. */
export function resolveI18nStub(name) {
  if (name === "../i18n/I18nProvider.jsx" || name === "./i18n/I18nProvider.jsx") {
    return defaultI18nStub;
  }
  if (name === "../i18n/config.js" || name === "./i18n/config.js") {
    return i18nConfig;
  }
  if (name === "../i18n/engine.js" || name === "./i18n/engine.js") {
    return i18nEngine;
  }
  if (name === "../i18n/countries.js" || name === "./i18n/countries.js") {
    return i18nCountries;
  }
  if (name === "../i18n/domain.js" || name === "./i18n/domain.js") {
    return i18nDomain;
  }
  if (name === "../i18n/cards-server.js" || name === "./i18n/cards-server.js") {
    return i18nCardsServer;
  }
  if (name === "../i18n/legal-server.js" || name === "./i18n/legal-server.js") {
    return i18nLegalServer;
  }
  if (name === "../i18n/details-client.js" || name === "./i18n/details-client.js") {
    return i18nDetailsClient;
  }
  if (name === "../i18n/formatters.js" || name === "./i18n/formatters.js") {
    return i18nFormatters;
  }
  if (name === "../brand-config.js" || name === "./brand-config.js") {
    return brandConfig;
  }
  if (name === "../hooks/useStaticRender.js" || name === "./useStaticRender.js") {
    return staticRender;
  }
  // A part drawn apart (docs/audits/2026-12-27/FAILURE_MODES_MATCH_REVEAL.md): the real module, in a plain boundary.
  if (name === "../services/part-code.js" || name === "./part-code.js") {
    return partCode;
  }
  if (name === "../components/Apart.jsx" || name === "./Apart.jsx") {
    return { __esModule: true, default: ({ fallback, children }) => React.createElement(React.Suspense, { fallback }, children) };
  }
  if (name === "../i18n/details-fr.js" || name === "./i18n/details-fr.js") {
    return { __esModule: true, default: detailsFr };
  }
  if (name === "../i18n/glossary-client.js" || name === "./i18n/glossary-client.js") {
    return glossaryClientStub;
  }
  return null;
}

const children = ({ children }) => children ?? null,
  nothing = () => null;
/** The plans with the paywall off: every block open, no lock drawn (hooks/useAccess.js, components/PlanGate.jsx). */
export function resolvePlanStub(name) {
  if (/(^|\/)useAccess\.js$/.test(name))
    return {
      useAccess: () => "open",
      useDepth: () => ({ open: true, depth: "" }),
      useLevel: () => 4,
      useWeekly: nothing,
      usePlayedPlan: nothing,
      MatchOfPage: { Provider: children },
    };
  if (/(^|\/)PlanGate\.jsx$/.test(name))
    return { __esModule: true, default: children, LockMark: nothing, PlanCount: nothing, PlanLock: nothing, PlanPill: children, PlanRow: nothing, PlansLink: children, ExportButton: nothing };
  if (/(^|\/)PlansLink\.jsx$/.test(name)) return { __esModule: true, default: children };
  return null;
}

/** The waiting sign (components/DotLoader.jsx): its words alone. */
export const DotLoader = children;

/** `file` relative to dashboard/frontend/src; `stubs` by import specifier. Returns module.exports. */
export async function compile(file, stubs) {
  const filename = path.join(root, "dashboard/frontend/src", file);
  const source = await fs.readFile(filename, "utf8");
  const code = compileSource(source, filename);
  const mod = { exports: {} };
  vm.runInThisContext("(function(require,module,exports){" + code + "\n})", { filename })(
    (name) => {
      if (name === "react") return "react" in stubs ? stubs.react : React;
      if (name.endsWith(".css")) return {};
      if (name in stubs) {
        const value = stubs[name];
        if (name.endsWith("FootballContext.jsx") && value && typeof value.useFootball === "function") {
          return {
            FootballDataContext: value.FootballContext,
            FootballFilterContext: value.FootballContext,
            FootballUIContext: value.FootballContext,
            useFootballData: value.useFootball,
            useFootballFilters: value.useFootball,
            useFootballUI: value.useFootball,
            ...value,
          };
        }
        return value;
      }
      const i18n = resolveI18nStub(name);
      if (i18n) return i18n;
      const plan = resolvePlanStub(name);
      if (plan) return plan;
      if (/(^|\/)DotLoader\.jsx$/.test(name)) return { __esModule: true, default: DotLoader };
      throw Error("Unexpected import " + name);
    },
    mod,
    mod.exports,
  );
  return mod.exports;
}
export const src = (file) => import(path.join(root, "dashboard/frontend/src", file));
