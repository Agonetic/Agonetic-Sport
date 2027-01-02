# The plugins

Agonetic Sport inside the AI a person already uses. We make and publish the plugin; the person picks it, signs in with their account, and reads what their plan opens. It is free with any account. The assistant built into the site is another thing: it needs Plus or Pro.

`agonetic-sport/` holds no program and no key: the MCP server's address (`backend/assistant`), one skill, a listing. One folder serves every application, each with its own manifest.

| Application | Manifest | Server | Sent as |
| --- | --- | --- | --- |
| Claude (web, desktop, phone, Claude Code) | `.claude-plugin/plugin.json` | `.mcp.json` | a public GitHub repository |
| ChatGPT and Codex | `plugin.json` | `mcp.json` | `chatgpt.zip` |
| Antigravity (Google) | `.antigravity-plugin/plugin.json` | `mcp_config.json` | a public GitHub repository |
| Gemini CLI (Google, companies) | `gemini-extension.json` | in the manifest | a public GitHub repository |
| Gemini (gemini.google.com) | none: Google has no store for these | the address, pasted by the person | nothing |

`node plugins/pack.mjs <folder>` makes the archives and names what is missing. `tests/plugins.test.mjs` holds the manifests to one another, to the server's tools, to the site's address and to each store's limits.

## Before any store

The order matters: each step needs the one before.

1. The licence. PitchAPI's written agreement must cover handing its figures to other applications.
2. The server, on: `backend/assistant/DEPLOYMENT.md`, then the OAuth server of Neon Auth (same file, section « The sign-in of the applications »).
3. A try by hand on the real site with a free account, a Plus and a Pro one, in Claude through the button of `/plugins`.
4. An account for the reviewers: Pro level, e-mail and password, no code to receive, a few favourites. Its password is typed in the stores' forms and written nowhere here.
5. A small public repository with the content of `agonetic-sport/` at its root (Claude and Antigravity read a repository). Then add its address as `repository` in the manifests.

## Claude

Read on 29 December 2026: [who can publish](https://claude.com/docs/directory/publish), [the checklist](https://claude.com/docs/plugins/pre-submission-checklist.md), [the server's criteria](https://claude.com/docs/connectors/building/review-criteria.md).

- Needs a paid Claude plan, with GitHub connected.
- In [the developer portal](https://claude.ai/directory/manage), two entries: « MCP connector » with the server's address, then « Plugin bundle » with the repository.
- Check first: `claude plugin validate plugins/agonetic-sport`.
- Until it is listed, people add the server by its address: the button of `/plugins` opens Claude with the address filled in. A free Claude account may hold one such connector.

## ChatGPT

Read on 28 and 29 December 2026: [submission](https://developers.openai.com/plugins/deploy/submission), [guidelines](https://developers.openai.com/plugins/plugin-guidelines).

- Needs an OpenAI Platform organisation whose owner's identity is verified (a person or a company).
- Send `chatgpt.zip`. The form gives a token that proves the domain: put it in Vercel as `OPENAI_APPS_CHALLENGE`, publish the site, and `/.well-known/openai-apps-challenge` answers it.
- Needs a video of the plugin at work: its address goes in `plugin.json`, `review.demo_recording_url`.
- The category is a title of their form: `Sports` is our guess, to correct there if it does not exist.
- Two rules shaped our answers: a plugin may neither show nor recommend a paid plan (the server says « hors de l'offre de ce compte » and names no plan), and may not help betting (no odds, no advice). OpenAI [answered another author](https://community.openai.com/t/would-a-read-only-sports-analytics-app-fit-the-chatgpt-directory/1418371) that win probabilities can be judged close to betting, case by case. If they refuse for that, take `prevision_match` out of the server first.

## Google

- [Antigravity](https://antigravity.google/docs/build-plugins/): `agy plugin validate --strict plugins/agonetic-sport`, then their [partner form](https://forms.gle/2EX5RFYPoJe1UgxR9). Without it, `agy plugin install <address of the repository>` works. It replaced Gemini CLI for individuals in June 2026.
- [Gemini](https://support.google.com/gemini/answer/17209137): « Connected Apps », « Add a custom app », the server's address. For now in the United States, in English, with a personal account. It registers itself with our sign-in server, which is why dynamic registration must be on.

## Once listed

Put the listing's address in `dashboard/shared/plugins.js` (`listing`): `/plugins` then sends people to it. A new version raises `version` in the manifests; a new tool needs a new review.
