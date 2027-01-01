// Shared by the MCP suites (not a suite itself): the server behind a real HTTP port, through the Lambda's own adapter.
import { createServer } from "node:http";
import { generateKeyPairSync, sign } from "node:crypto";
import { StoreRefusal } from "../../account/src/store-client.mjs";
import { readKey } from "../../account/src/keys.mjs";
import { lambdaHandler } from "../src/mcp/lambda.mjs";

export const SITE = "https://site.test";
export const ADDRESS = `${SITE}/mcp`;
export const ISSUER = "https://auth.test/base/auth";
export const NOW = 1_798_100_000; // 2026-12-24
/** The application the tokens are made for: a client names itself by the address of its own page. */
export const APP = "https://app.test/client.json";

/** A store that knows its keys, its accounts and the applications let in, and keeps what it was asked: `calls`, who came in; `counted`, what they were given. */
export function fakeStore({ keys = [], accounts = {}, apps = [APP], refusal = null } = {}) {
  const calls = [],
    counted = [];
  return {
    calls,
    counted,
    async call(command, fields) {
      if (command === "countRecords") return void counted.push(fields);
      calls.push({ command, ...fields });
      if (refusal) throw refusal;
      const known = command === "useMcpKey" ? keys.find((k) => readKey(k.text).keyId === fields.keyId && readKey(k.text).secretHash === fields.secretHash)?.accountId : fields.accountId;
      if (!known) throw new StoreRefusal("KEY_INVALID", "no such key");
      if (command === "useMcp" && !apps.includes(fields.clientId)) throw new StoreRefusal("APP_UNKNOWN", "not let in");
      return { accountId: known, level: accounts[known] ?? 1, left: { hour: 59, month: 1999 } };
    },
  };
}

/** `serve` on a local port, each request crossing the Function URL's event and answer. */
export async function listen(serve) {
  const handler = lambdaHandler(serve);
  const server = createServer(async (req, res) => {
    const chunks = [];
    for await (const chunk of req) chunks.push(chunk);
    const body = Buffer.concat(chunks);
    const { pathname, search } = new URL(req.url, "http://local");
    const out = await handler({
      version: "2.0", rawPath: pathname, rawQueryString: search.slice(1), headers: req.headers, requestContext: { http: { method: req.method, path: pathname } },
      ...(body.length && { body: body.toString("base64"), isBase64Encoded: true }),
    });
    res.writeHead(out.statusCode, out.headers);
    res.end(out.body);
  });
  await new Promise((resolve) => server.listen(0, "127.0.0.1", resolve));
  return { url: new URL(`http://127.0.0.1:${server.address().port}/mcp`), close: () => new Promise((resolve) => (server.closeAllConnections(), server.close(resolve))) };
}

const b64 = (value) => Buffer.from(JSON.stringify(value)).toString("base64url");
/** An issuer's Ed25519 key, its tokens and its key set (signed with node:crypto, not with the library under test). */
export function issuerKey(kid = "k1") {
  const { privateKey, publicKey } = generateKeyPairSync("ed25519");
  return {
    jwks: { keys: [{ ...publicKey.export({ format: "jwk" }), kid, alg: "EdDSA", use: "sig" }] },
    token(claims = {}, header = {}) {
      const all = { iss: ISSUER, aud: ADDRESS, sub: "acc-oauth", client_id: APP, iat: NOW - 10, exp: NOW + 3590, ...claims };
      const body = `${b64({ alg: "EdDSA", typ: "JWT", kid, ...header })}.${b64(Object.fromEntries(Object.entries(all).filter(([, v]) => v !== null)))}`;
      return `${body}.${sign(null, Buffer.from(body), privateKey).toString("base64url")}`;
    },
  };
}
