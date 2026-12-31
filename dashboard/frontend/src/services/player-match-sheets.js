import { apiUrl } from "../data-url.js";
import {
  firstGroupFailure,
  publicApiFetch,
  publicApiRetryAt,
} from "./public-api-fetch.js";
import { worthAnotherTry } from "./match-resources.js";

const MATCH = /^m_(?:[A-Za-z0-9]{6}|v\d{7})$/;

// A best-effort result can keep its successful rows while being eligible for a
// new read on the next visit. The marker must not keep a history alive.
const retryAt = new WeakMap();
export function canRetrySheets(value) {
  const deadline = retryAt.get(value);
  return deadline !== undefined && deadline <= Date.now();
}

function rememberFailure(entry, error) {
  if (worthAnotherTry(entry))
    retryAt.set(
      entry,
      error.retryAt ?? (!error.status || error.status >= 500 ? 0 : Infinity),
    );
}

// Only player history needs a retry deadline per sheet. Use the same
// admission, authorization and connection handling as individual match reads.
async function request(path, signal, kind) {
  const response = await publicApiFetch(
    apiUrl("/api/matches/" + path),
    {
      headers: { Accept: "application/json" },
      signal,
    },
    undefined,
    kind,
  );
  // A malformed success can still carry a server wait. Keep it on
  // missing members without discarding the ones that did arrive.
  const held =
    response.headers?.has?.("retry-after") ||
    (response.ok && response.headers?.has?.("x-amzn-errortype"));
  const retryAt = publicApiRetryAt(response) ?? (held ? Infinity : undefined);
  let body;
  try {
    body = await response.json();
    if (body === null) throw new TypeError();
  } catch (error) {
    signal?.throwIfAborted();
    if (error?.name === "AbortError") throw error;
    const unavailable = new Error(
      "La connexion aux données est momentanément indisponible.",
    );
    unavailable.status = response.status;
    if (retryAt !== undefined) unavailable.retryAt = retryAt;
    // Like a missing member, a broken JSON body can recover on a later visit.
    else if (
      response.ok &&
      (kind === "group-retry" ||
        (response.status === 200 &&
          /^application\/json(?:\s*;|$)/i.test(
            response.headers?.get?.("content-type"),
          )))
    )
      unavailable.retryAt = 0;
    throw unavailable;
  }
  if (response.ok && !body.error) return { data: body?.data, retryAt };
  const error = new Error(
    body.error?.message || "Les données ne sont pas disponibles.",
  );
  error.code = body.error?.code;
  error.status = response.status;
  if (retryAt !== undefined) error.retryAt = retryAt;
  // The retry already spent the extra read. Leave fallback to a later visit.
  else if (
    kind === "group-retry" &&
    ((response.status === 404 && error.code === "RESOURCE_NOT_FOUND") ||
      (response.status === 413 && error.code === "PAGE_TOO_LARGE"))
  )
    error.retryAt = 0;
  else if (
    firstGroupFailure(response) &&
    !response.headers?.has?.("x-amzn-errortype") &&
    body.ok === false &&
    body.available === false &&
    error.code === "DATA_UNAVAILABLE" &&
    body.error.retry === true
  )
    error.transient = true;
  throw error;
}

function sheet(reply, id, section) {
  const answer = id ? reply.data[id] : reply;
  if (answer?.error?.code === "RESOURCE_NOT_FOUND")
    throw Object.assign(new Error(answer.error.message), {
      code: answer.error.code,
    });
  const data = answer?.data;
  const validSide = (side) =>
    !side || (Array.isArray(side.starters) && Array.isArray(side.subs));
  if (
    !MATCH.test(data?.match_id) ||
    (id && data.match_id !== (answer.aliasOf ?? id)) ||
    !(section === "events"
      ? Array.isArray(data.events) &&
        data.events.every(
          (e) => e?.event_type === null || typeof e?.event_type === "string",
        )
      : Object.hasOwn(data.home_team ?? {}, "id") &&
        Object.hasOwn(data.away_team ?? {}, "id") &&
        validSide(data.home) &&
        validSide(data.away))
  )
    throw Object.assign(new Error("Données indisponibles."), {
      retryAt: reply.retryAt,
    });
  return { data, source: "api" };
}

/** A group's members are the cache misses, each still held by its own readers. */
async function together(client, section, misses, groups) {
  const active = misses.filter(({ signal }) => !signal.aborted);
  if (active.length < 2) return null;
  const controller = new AbortController();
  let stopWaiting;
  const leave = () => {
    stopWaiting?.();
    if (active.every(({ signal }) => signal.aborted)) controller.abort();
  };
  for (const { signal } of active) signal.addEventListener("abort", leave);
  try {
    const ids = active
      .map(({ id }) => id)
      .sort()
      .join();
    const manifest = client.manifest;
    const ask = async (kind) => {
      controller.signal.throwIfAborted();
      const response = await request(
        `${section}?ids=${ids}`,
        controller.signal,
        kind,
      );
      if (!response?.data)
        throw Object.assign(new Error("Données indisponibles."), {
          retryAt: response?.retryAt,
        });
      return response;
    };
    const first = ask("group");
    groups.pending.add(first);
    groups.sent++;
    try {
      return await first;
    } catch (error) {
      // Only a single failed group among otherwise working reads. Wait for
      // its peers before deciding, and never retry a throttle or an outage.
      groups.pending.delete(first);
      const wanted = () =>
        client.manifest === manifest &&
        active.every(({ signal }) => !signal.aborted);
      if (
        ++groups.failed !== 1 ||
        !error.transient ||
        groups.sent < 2 ||
        !wanted()
      )
        throw error;
      // A sibling may still have its own reader after this group leaves.
      if (groups.pending.size)
        await new Promise((resume) => {
          stopWaiting = resume;
          Promise.allSettled(groups.pending).then(resume);
        });
      if (groups.failed !== 1 || !wanted()) throw error;
      return await ask("group-retry");
    } finally {
      groups.pending.delete(first);
    }
  } finally {
    for (const { signal } of active) signal.removeEventListener("abort", leave);
  }
}

// A partial group may leave just one cold member, even on a narrower page.
// Its individual endpoint names the canonical match directly, without aliasOf.
// Keep the group's validation and wait rules before warming the shared cache.
async function member(section, match, signal) {
  signal.throwIfAborted();
  const reply = await request(`${match.id}/${section}`, signal, "member");
  return sheet(reply, null, section);
}

function groupLoader(client, section, groups, unsupported) {
  const misses = [];
  let group,
    single = Promise.resolve();
  return async (match, signal) => {
    misses.push({ id: match.id, signal });
    // Only actual loaders join. Fresh or pending entries already have a source.
    group ??= Promise.resolve()
      .then(() => together(client, section, misses, groups))
      .catch((error) => {
        // A cached manifest can outlive an API rollback. A throttle, a failed
        // connection or a busy server must never turn into twenty new reads.
        if (error.retryAt !== undefined) {
          // A refusal of the set says nothing about coverage for a member.
          if (error.code === "RESOURCE_NOT_FOUND")
            throw Object.assign(new Error(error.message), {
              retryAt: error.retryAt,
            });
          throw error;
        }
        if (error.status === 404 && error.code === "RESOURCE_NOT_FOUND")
          unsupported();
        else if (error.status !== 413 || error.code !== "PAGE_TOO_LARGE")
          throw error;
        return null;
      });
    const answers = await group;
    signal.throwIfAborted();
    if (answers) return sheet(answers, match.id, section);
    // One cold key left, an older API or a group over the size limit.
    const next = single.then(() => member(section, match, signal));
    single = next.catch(() => {});
    return next;
  };
}

/** Visit each complete sheet as it arrives, without keeping a second copy of
 * the client's match history. Only this read groups the endpoint loaders. */
export async function visitPlayerSheets(
  client,
  rows,
  section,
  { signal, result },
  visit,
) {
  const native = rows.filter(({ match }) => MATCH.test(match?.id));
  const limit = client.manifest?.capabilities?.matchSheets;
  const readers = section === "events" ? 3 : 2;
  // Share a long list evenly between the existing readers. One failed request
  // then leaves fewer gaps, without adding a round trip for a full season.
  const groups = Math.min(readers, Math.ceil(native.length / 10));
  let size =
    Number.isSafeInteger(limit) && limit >= 2 && groups
      ? Math.min(limit, 20, Math.ceil(native.length / groups))
      : 1;
  const batch = { sent: 0, failed: 0, pending: new Set() };
  let index = 0;
  async function read(row, load) {
    signal?.throwIfAborted();
    const { match } = row;
    const key = `${match.id}:${section}`;
    try {
      // Each failed member belongs to its own client entry, even when the
      // next selection overlaps only part of the old one. A recovered entry
      // in the shared cache is still usable, so do not force a network read.
      const retryFailed = canRetrySheets(client.payloads?.get(key));
      const entry = await client.ensureEndpoint(match, section, false, {
        signal,
        load:
          load ||
          (retryFailed
            ? (match, signal) => member(section, match, signal)
            : undefined),
        retryFailed,
        onFailure: load || retryFailed ? rememberFailure : undefined,
      });
      signal?.throwIfAborted();
      const value = entry ?? client.payloads?.get(key);
      if (worthAnotherTry(value)) {
        // A history waits for every group. A narrower selection still observes
        // each member's own deadline, including an indefinite policy refusal.
        retryAt.set(
          result,
          Math.max(retryAt.get(result) ?? 0, retryAt.get(value) ?? Infinity),
        );
      }
      // Older clients may only have recorded another widget's pending event read.
      const data =
        section === "events" && value?.loading
          ? (await client.request(`matches/${match.id}/events`, { signal }))
              .data
          : value?.data;
      if (data) visit(row, data);
    } catch (error) {
      if (signal?.aborted) throw signal.reason || error;
    }
  }
  async function worker() {
    while (index < native.length) {
      signal?.throwIfAborted();
      const chunk = native.slice(index, index + size);
      index += chunk.length;
      const load =
        chunk.length > 1
          ? groupLoader(client, section, batch, () => {
              size = 1;
            })
          : undefined;
      await Promise.all(chunk.map((row) => read(row, load)));
    }
  }
  await Promise.all(
    Array.from({ length: Math.min(readers, native.length) }, worker),
  );
  signal?.throwIfAborted();
}
