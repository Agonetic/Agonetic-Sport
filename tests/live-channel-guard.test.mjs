// What the live's AppSync namespace lets a browser subscribe to (infra/aws/live.yaml, CodeHandlers).
//
// The key that opens the socket is public, and AWS bills every message delivered. On 28 December 2026
// one connection could subscribe to /live/* and receive every match.
//
// Failure modes, and what is expected:
// - a wildcard, at any depth, or a channel that is not a match's -> refused;
// - the channel the site asks for, built by its own client from every kind of match id -> accepted;
// - the broadcast changes the events -> they leave as they came;
// - the spend guard (guard.yaml) rewrites its line -> nothing is broadcast, and the rest still works.
import test from "node:test";
import assert from "node:assert/strict";
import { readFile } from "node:fs/promises";

const yaml = await readFile(new URL("../infra/aws/live.yaml", import.meta.url), "utf8");
const block = yaml.match(/\n {6}CodeHandlers: \|\n((?: {8}.*\n)+)/)?.[1].replace(/^ {8}/gm, "");

const load = async (code) => {
  const local = code.replace("import { util } from '@aws-appsync/utils';", "const util = { unauthorized() { throw new Error('Unauthorized'); } };");
  assert.notEqual(local, code);
  return import(`data:text/javascript,${encodeURIComponent(local)}`);
};
const ctx = (path, events = []) => ({ info: { channel: { path, segments: path.split("/").slice(1) } }, events });

test("a subscription names one match", async () => {
  assert.ok(block, "live.yaml: the namespace has no CodeHandlers");
  const { onSubscribe } = await load(block);
  for (const path of ["/live/*", "/live/match/*", "/live/match/m-*", "/live/match/m-abc123/*", "/live/match", "/live/match/", "/live/other/m-abc123", "/live/match/m-abc123/x", "/live"])
    assert.throws(() => onSubscribe(ctx(path)), /Unauthorized/, path);
  for (const id of ["m_3qap9x", "m_v1234567", "m_v1234567890"])
    assert.doesNotThrow(() => onSubscribe(ctx(`/live/match/${id.replace(/_/g, "-")}`)), id);
});

test("the broadcast leaves the events as they came, and stops on the guard's line", async () => {
  const events = [{ id: "1", payload: { revision: 4 } }];
  assert.deepEqual((await load(block)).onPublish(ctx("/live/match/m-3qap9x", events)), events);
  const cut = block.replace("const BROADCAST = true;", "const BROADCAST = false;");
  assert.notEqual(cut, block);
  assert.deepEqual((await load(cut)).onPublish(ctx("/live/match/m-3qap9x", events)), []);
});
