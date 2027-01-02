import { defaultI18nContext, React } from "./render-component.mjs";
import { mount, tree } from "./render-tree.mjs";

const h = React.createElement;
// List controls receive a fresh, path-only builder on each useFootball call.
// Row tests also change the season, language or URL builder independently.
export async function savedLists(t, lists, { activeList = "main", pathOnly = false } = {}) {
  const page = await mount(t);
  if (pathOnly) {
    const element = document.createElement;
    document.createElement = (name) => ({ ...element(name), focus() {} });
  }
  let raw = JSON.stringify({ version: 1, activeList, lists });
  window.localStorage = {
    getItem: () => raw,
    setItem: (_, value) => (raw = value),
  };
  const controls = {};
  const links = [],
    builds = [],
    bookmarks = [],
    media = [],
    feedback = [];
  const Football = React.createContext(null);
  const Language = React.createContext(defaultI18nContext);
  const load = tree({
    react: {
      ...React,
      createElement(type, props, ...children) {
        if (type === "input") controls.input = props;
        if (props?.className?.startsWith("favorites-"))
          controls[props.className] = props;
        if (props?.className?.startsWith("research-bookmark")) {
          controls.bookmark = props;
          bookmarks.push(props);
        }
        if (props?.className === "favorites-list-pill")
          controls[props.key] = props;
        return h(type, props, ...children);
      },
    },
    "hooks/FootballContext.jsx": {
      useFootball: pathOnly
        ? () => ({ href: route() })
        : () => React.useContext(Football),
    },
    "i18n/I18nProvider.jsx": { useI18n: () => React.useContext(Language) },
    "next/link": {
      __esModule: true,
      default(props) {
        links.push(props);
        return props.children;
      },
    },
    "components/UI.jsx": { Media: (props) => (media.push(props), null) },
    "components/Icon.jsx": { __esModule: true, default: () => null },
    "components/PageFeedback.jsx": {
      __esModule: true,
      default: (props) => (feedback.push(props), null),
    },
  });
  const { ResearchProvider, useResearch } = load("hooks/ResearchContext.jsx");
  const { ResearchLists } = load("components/ResearchUI.jsx");
  let current;
  function Probe() {
    current = useResearch();
    return null;
  }
  const route =
    (query = "focus=all") =>
    (path, params) => {
      if (params.id) builds.push(params.id);
      if (pathOnly) return path;
      return path + "?" + new URLSearchParams(params) + "&" + query;
    };
  let context = { season: "2029/2030", href: route() };
  const show = async (kind = "players", patch, lang = defaultI18nContext) => {
    context = { ...context, ...patch };
    await page.render(
      h(
        Language.Provider,
        { value: lang },
        h(
          Football.Provider,
          { value: context },
          h(ResearchProvider, null, h(Probe), h(ResearchLists, { kind })),
        ),
      ),
    );
  };
  return {
    show,
    controls,
    route,
    links,
    builds,
    bookmarks,
    media,
    feedback,
    reset() {
      for (const seen of [links, builds, bookmarks, media, feedback])
        seen.length = 0;
    },
    current: () => current,
    act: page.act,
    update: (patch) =>
      page.act(() => current.update((data) => ({ ...data, ...patch }))),
  };
}
