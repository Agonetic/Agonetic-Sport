# The assistant and the MCP server: how to open, change and stop them

> Résumé : tout est éteint par défaut. Deux interrupteurs SSM, `/vega/v2/assistant-deploy` et `/vega/v2/mcp-deploy`,
> créent chacun leur fonction au prochain Deploy complet. L'assistant demande d'abord une clé Anthropic avec un plafond
> mensuel. Le serveur MCP attend l'accord écrit de PitchAPI ; les plugins de Claude, ChatGPT et Google (`plugins/README.md`)
> attendent en plus la connexion par compte (Neon Auth). La section 2 est la marche à suivre du propriétaire.

Status (31 December 2026): both functions exist since Deploy 398, for the private beta alone (beta.agonetic.com: the two site
variables are set for the branch `beta`). The public site shows neither. Since Deploy 409 the MCP server takes
the tokens of Neon Auth's OAuth server too, on with the private beta's settings (section 2, the sign-in of the applications).

## 1. What there is

Stack `vega-v2-account-ai` (`infra/aws/account-ai.yaml`), deployed by step 11a of `deploy.sh`, after the account API:

| Function | Address | Limits | Holds |
|---|---|---|---|
| `vega-v2-account-assistant` | Function URL, answer in stream | 120 s, 1024 MB, 10 copies | The Anthropic key, the pass key |
| `vega-v2-account-mcp` | Function URL, whole answer | 30 s, 1024 MB, 5 copies | The pass key |

Both are outside the VPC and may only write their log and invoke `vega-v2-account-store`. Logs: 14 days. The secrets are
NoEcho parameters, then environment variables, as the account API's: whoever may read a function's configuration in the
AWS account sees them.

**The roles stack needs no update**: `deploy-roles.yaml` already covers the names `vega-v2-account*`, the uploads under
`releases/v2-account/` and the store's invocation (`test_workload_boundary.py`, `test_deploy_grants.py`).

The store's tables are `backend/account/sql/006_assistant_and_keys.sql`, applied by the migrate task of the first whole
Deploy that carries it while `/vega/v2/account-deploy` is `on`, whatever the two switches. An account migration stops
neither the worker nor the backfill: only those of `backend/sql` can.

## 2. To open, in this order

Before: the branch is merged, and the account API is deployed (`backend/account/DEPLOYMENT.md`, section 3). The commands
run on the owner's Mac.

```sh
aws login --profile agonetic
put() { aws ssm put-parameter --profile agonetic --region us-east-2 --overwrite "$@"; }
```

### The assistant

**1. The Anthropic key** (owner; Claude Console). Create a workspace for this use alone, give it a monthly spend limit,
then create the key in it. The limit is what really stops the spending: nothing in AWS does.
Before opening to more than the beta, read the key's rate too (Console, Limits): a new organization takes few requests a minute, a
question makes two or three, and past the rate readers wait without a word, then get `ASSISTANT_BUSY`.

**2. The key in SSM**, through a file, never on a command line:

```sh
umask 077; pbpaste | tr -d '\n' > /tmp/anthropic-key   # the key copied from the Console
put --type SecureString --name /vega/v2/anthropic-api-key --value file:///tmp/anthropic-key
rm /tmp/anthropic-key
```

**3. The AWS budget** (owner): `vega-v2-budget` must exist (`infra/aws/README.md`, « Spend alerts »). It watches AWS only.

**4. The switch, then a Deploy** (GitHub, Actions, « Deploy », components `all`):

```sh
put --type String --name /vega/v2/assistant-deploy --value on
```

The preflight names anything missing and stops before any change. The log ends with `assistant: https://….on.aws/`.

**5. Check**, before the site shows it:

```sh
# 401 SESSION_REQUIRED; 503 NOT_CONFIGURED: read the function's log
curl -i -X POST -H 'content-type: application/json' --data '{}' <the address>assistant/ask
```

**6. The site** (owner; Vercel, Production, server-side): `ASSISTANT_API_ORIGIN` = that address without its final slash,
then a new deployment of the site. Without the variable, the page and its entries do not exist.

The alerts' e-mails point to « Mon compte », Assistants IA: `ALERTS_PAGE` in `backend/account/src/alert-mails.mjs` holds the private
beta's address, to change for `https://app.agonetic.com/compte#assistants` in the Deploy that opens Agon to the public.
Their picture is drawn by the public site (`/api/alert-image`): `main` must have that route when the check starts to send, or the
e-mails leave without it (`plain` in the check's line). The beta cannot serve it, for it asks an e-mail program to sign in.

**On the private beta**, the same variable goes to the Preview environment, for the branch `beta` alone. So does
`VEGA_MCP_ORIGIN`; Vercel's sign-in stops an application at beta.agonetic.com/mcp, so « Mon compte » and `/plugins` give
there the function's own address, with the key in the Claude Code command.

### The MCP server

**1. PitchAPI's written agreement** (owner). The server hands their data to a third party's client. Do not go further
without it: no code checks this.

**2. The paywall is on** (`/vega/v2/paywall`; `backend/account/DEPLOYMENT.md`, section 6). A free account may use this server:
with the paywall off, the reserved figures would answer every account. The Deploy refuses the server otherwise. Never turn
the paywall off while the server is on.

**3. The address a client types**, a path of the site (its origin must be in `/vega/v2/site-origins`), and the switch:

```sh
put --type String --name /vega/v2/mcp-address --value https://app.agonetic.com/mcp
put --type String --name /vega/v2/mcp-deploy --value on
```

For the private beta, the address is the function's own: the one the log of a first Deploy ends with, then `mcp`. The
Deploy accepts that one too, and a server turned off then on again has another: put the site's back first.

**4. A Deploy** (`all`). The log ends with `mcp: https://….on.aws/`.

**5. Check**: `curl -i -X POST <the address>mcp` answers `401 KEY_REQUIRED`.

**6. The site** (owner; Vercel, Production): `VEGA_MCP_ORIGIN` = that address without its final slash, then a new
deployment. The site then relays `/mcp`, and « Mon compte » makes the keys.

### The sign-in of the applications

Without it, only a personal key opens the server, and Claude, ChatGPT and Gemini have no field for one: no plugin works.
Neon Auth serves OAuth itself ([its page](https://neon.com/docs/auth/guides/plugins/oauth-provider), in beta): the site
gives it two pages and holds no secret. **It changes the production sign-in service: the owner's agreement first.**

The settings name one site and one server: the private beta's, then the public site's in their place at the opening (Neon
links the applications that register themselves to a single MCP resource).

**1. The server, then the pages.** The Deploy that brings the functions of a version comes before its site: the page asks the
account API for the list of applications. `/autoriser` must answer 200 on the site named below.

**2. Neon Auth, OAuth server** (the Console, or the Neon connector's `update_auth_oauth_server`):

| Setting | Private beta | Public site |
|---|---|---|
| Login page | `https://beta.agonetic.com/autoriser/connexion` | `https://app.agonetic.com/autoriser/connexion` |
| Consent page | `https://beta.agonetic.com/autoriser` | `https://app.agonetic.com/autoriser` |
| MCP resource, the same text as `/vega/v2/mcp-address` | `https://<the function>.lambda-url.us-east-2.on.aws/mcp` | `https://app.agonetic.com/mcp` |
| Dynamic registration (off by default) | on | on: Gemini and ChatGPT register themselves (`plugins/README.md`) |

Both sites must be trusted domains of Neon Auth. On the beta, the person who connects an application needs their place in the
Vercel team, as for any page there.

**3. The issuer**, copied from what Neon serves, not typed: `curl <the Auth URL>/.well-known/oauth-authorization-server`,
field `issuer`, then a Deploy `all`:

```sh
put --type String --name /vega/v2/mcp-issuer --value <issuer>
```

**4. Check**: `curl <the server's origin>/.well-known/oauth-protected-resource/mcp` names that issuer, then Claude through the
button of `/plugins`, with a free account and a paid one. A person signed in on the site before must still be.

**To take an application out**, a person uses « Déconnecter » in « Mon compte »: the server refuses it from its next request.
Neon keeps its refresh token good (`delete-consent` of Better Auth 1.7.27 erases the agreement alone); a token renewed that
way opens nothing here.

**To stop it**: delete `/vega/v2/mcp-issuer` and run a Deploy; every token is then refused, the keys go on. Then turn the
OAuth server off in Neon.

## 3. What a Deploy does, and how to turn off

Only a whole Deploy (`all`, or an `auto` that resolves to it) reads the switches.

| Switches | What the Deploy does |
|---|---|
| Both absent (today) | One line in the log. Nothing else is read, nothing is made. A stack that exists stays as it is. |
| One `on` | Its function is made or updated. The other, `off` or absent, has none. |
| One goes from `on` to `off` | Its function, its address, its alarms and its copy of the secrets are deleted. Its log stays 14 days. |
| Both `off`, or one `off` and the other absent | The stack keeps the two logs alone; without a stack, nothing is made. |
| One `on`, something missing or malformed | Refused before any change, each problem named, no value printed. |
| Another value than `on` or `off` | Refused before any change. |

**To stop at once**, without a Deploy:

- the assistant: disable the key in the Claude Console. Each question then ends in an error and is given back;
- either one, from the Mac (`vega-v2-account-assistant` or `vega-v2-account-mcp`; every request is then refused):

  ```sh
  aws lambda put-function-concurrency --profile agonetic --region us-east-2 \
    --function-name vega-v2-account-mcp --reserved-concurrent-executions 0
  ```

  To resume, the same command with the number of copies of section 1. A Deploy may not put it back by itself.

**To close properly**: remove the Vercel variable and deploy the site, so that nobody meets a dead page; then the switch
to `off` and a Deploy `all`.

**On again after `off`**: the function has a **new address**. Update the Vercel variable.

**If the first creation failed**, the next preflight says `ROLLBACK_COMPLETE` and gives the command that deletes the stack.

## 4. The cost

Three limits, from the reader to the invoice:

1. the quotas per account, paid plans alone (`dashboard/shared/assistant-plans.js`);
2. the alarm `vega-v2-account-assistant-requests`: 500 requests or more in a day, mailed to the owners. It warns, it stops
   nothing, and it counts refused requests too. The number is `AssistantDailyRequests` in `account-ai.yaml`;
3. the workspace's monthly limit in the Claude Console. Reached, every question fails and is given back until it is raised
   or the month ends.

Two more alarms tell of five failures in 15 minutes (`…-assistant-errors`, `…-mcp-errors`). The MCP server calls no model.
A last one, `vega-v2-account-mcp-copy`, says that an account was held back for having read more different players, clubs and matches
than its plan gives. Which one, in the accounts' base: `SELECT account_id, day, bit_count(seen) FROM account.mcp_records ORDER BY 3 DESC LIMIT 10`.
One account now and then is a curious person; several the same day look like a copy shared between accounts.
Each answer's log line gives its tokens, its model and its cost in millionths of a dollar (`src/agent/cost.mjs`); the Console's invoice
has the last word. It also gives the wait in milliseconds, `first` to the first word or chart and `ms` to the end.

## 5. To change something

| What | Where | Then |
|---|---|---|
| The model | `put --type String --name /vega/v2/assistant-model --value claude-…`; absent, the code's `DEFAULT_MODEL`. Its price first, in `src/agent/cost.mjs`: without one the assistant stays closed | Deploy `all` |
| The effort | `/vega/v2/assistant-effort`: `low`, `medium`, `high`, `xhigh` or `max`; absent, `DEFAULT_EFFORT` | Deploy `all` |
| The quotas | `dashboard/shared/assistant-plans.js`, by a commit | Deploy `all` (the store counts with them) and the site's publication (it shows them) |
| The Anthropic key | A second key in the same workspace, then step 2 of the assistant | Deploy `all`, one question asked on the site, then delete the old key in the Console |

**The function before the page.** The assistant refuses a question that carries a field it does not know. A page that sends
one more (the conversation's name, since the history) goes online after the Deploy of the function that reads it, on the
beta as on the public site; the function answers an older page as before.

To go back to a default, delete the parameter: `aws ssm delete-parameter --profile agonetic --region us-east-2 --name <name>`.

## 6. Not verified yet

Seen at Deploy 398 (31 December 2026): AWS creates the stack at the first try; without a session the assistant answers 401
on its own address and through the site's relay, and the MCP server 401 without a key. Still to be seen:

- The stream through the Function URL and the site's relay.
- That a real client connects through the site's `/mcp`: Claude does at the function's own address (31 December 2026, a sign-in
  then five calls, the slowest 1.3 s). ChatGPT and Gemini: not tried.
- The head of a comparison in Claude (FAILURE_MODES.md, M36), once deployed. The chart shows there since Deploy 411, and our logo above it (seen on
  1 January 2027).
