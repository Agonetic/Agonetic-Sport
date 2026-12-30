/**
 * The applications in which Agonetic Sport can be added (/plugins, « Mon compte »). `listing`: the address of its page in
 * the application's own store, once it is published there; until then the page tells how to add it by its address.
 * `add`: a link of the application's, with the address already in it where it takes one; `paste`: the person has to paste it.
 */
export const PLUGIN_NAME = "Agonetic Sport";

export const PLUGINS = Object.freeze([
  {
    id: "claude",
    name: "Claude",
    listing: null,
    // https://claude.com/docs/connectors/building/directory-vs-custom.md
    add: (address) =>
      `https://claude.ai/customize/connectors?modal=add-custom-connector&connectorName=${encodeURIComponent(PLUGIN_NAME)}&connectorUrl=${encodeURIComponent(address)}`,
  },
  {
    id: "chatgpt",
    name: "ChatGPT",
    listing: null,
    add: () => "https://chatgpt.com/plugins",
    paste: true,
  },
  {
    id: "gemini",
    name: "Gemini",
    listing: null,
    add: () => "https://gemini.google.com/app",
    paste: true,
  },
  { id: "other", listing: null, add: null, paste: true },
]);
