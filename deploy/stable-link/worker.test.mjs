// The Worker's half of the stable link. Run: node --test deploy/stable-link/worker.test.mjs
// tests/test_stable_link.py signs the same vector, so the two halves stay in step.
import assert from "node:assert/strict";
import { test } from "node:test";

import worker from "./worker.js";

const KEY = "0123456789abcdef".repeat(4);
const TS = 1764633600;
const URL_A = "https://quiet-river-stone-demo.trycloudflare.com";
const SIG = "ca8bc69344610cf0210482f9ca878c2bca6b45289aa74bd427b84e214eaecf85";
const BASE = "https://edurev-link.example.workers.dev";

function memoryKv(initial = {}) {
  const store = new Map(Object.entries(initial));
  return {
    store,
    async get(key, type) {
      const value = store.get(key);
      if (value === undefined) return null;
      return type === "json" ? JSON.parse(value) : value;
    },
    async put(key, value) {
      store.set(key, value);
    },
  };
}

function environment(kv = memoryKv(), key = `${KEY}\r\n`) {
  // The key arrives with a trailing newline when piped from PowerShell.
  return { LINK: kv, LINK_KEY: key };
}

function post(body, path = "/__link") {
  return new Request(`${BASE}${path}`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: typeof body === "string" ? body : JSON.stringify(body),
  });
}

async function withClock(seconds, run) {
  const real = Date.now;
  Date.now = () => seconds * 1000;
  try {
    return await run();
  } finally {
    Date.now = real;
  }
}

test("a signed update from the hub is stored", async () => {
  const env = environment();
  const response = await withClock(TS + 10, () => worker.fetch(post({ url: URL_A, ts: TS, sig: SIG }), env));
  assert.equal(response.status, 200);
  assert.deepEqual(JSON.parse(env.LINK.store.get("current")), { url: URL_A, ts: TS });
});

test("visitors are redirected, path and query kept, never cached", async () => {
  const env = environment(memoryKv({ current: JSON.stringify({ url: URL_A, ts: TS }) }));
  const response = await worker.fetch(new Request(`${BASE}/student?tab=prepare`), env);
  assert.equal(response.status, 302);
  assert.equal(response.headers.get("Location"), `${URL_A}/student?tab=prepare`);
  assert.equal(response.headers.get("Cache-Control"), "no-store");
});

test("a path cannot carry visitors to another host", async () => {
  const env = environment(memoryKv({ current: JSON.stringify({ url: URL_A, ts: TS }) }));
  const response = await worker.fetch(new Request(`${BASE}//evil.example/login`), env);
  assert.equal(new URL(response.headers.get("Location")).host, new URL(URL_A).host);
});

test("before the first update, a page that retries by itself", async () => {
  const response = await worker.fetch(new Request(`${BASE}/`), environment());
  assert.equal(response.status, 503);
  assert.match(await response.text(), /tries again by itself/);
});

test("a wrong signature is refused and changes nothing", async () => {
  const env = environment();
  const forged = SIG.replace(/^ca/, "cb");
  const response = await withClock(TS, () => worker.fetch(post({ url: URL_A, ts: TS, sig: forged }), env));
  assert.equal(response.status, 403);
  assert.equal(env.LINK.store.size, 0);
});

test("the signature binds the name: the same signature for another tunnel fails", async () => {
  const other = "https://attacker-owned-tunnel.trycloudflare.com";
  const response = await withClock(TS, () => worker.fetch(post({ url: other, ts: TS, sig: SIG }), environment()));
  assert.equal(response.status, 403);
});

test("only a quick-tunnel name can ever be stored, whatever the key holder sends", async () => {
  for (const url of ["https://evil.example", "https://api.trycloudflare.com", `${URL_A}/path`, "http://a-b.trycloudflare.com"]) {
    const response = await worker.fetch(post({ url, ts: TS, sig: SIG }), environment());
    assert.equal(response.status, 400, url);
  }
});

test("a captured update goes stale after five minutes", async () => {
  const response = await withClock(TS + 301, () => worker.fetch(post({ url: URL_A, ts: TS, sig: SIG }), environment()));
  assert.equal(response.status, 403);
});

test("an older update cannot replace a newer one", async () => {
  const env = environment(memoryKv({ current: JSON.stringify({ url: "https://newer-name-here.trycloudflare.com", ts: TS + 5 }) }));
  const response = await withClock(TS, () => worker.fetch(post({ url: URL_A, ts: TS, sig: SIG }), env));
  assert.equal(response.status, 409);
});

test("malformed and oversized bodies are refused", async () => {
  assert.equal((await worker.fetch(post("not json"), environment())).status, 400);
  assert.equal((await worker.fetch(post("x".repeat(2000)), environment())).status, 413);
  assert.equal((await worker.fetch(post({ url: URL_A, ts: "1", sig: SIG }), environment())).status, 400);
});

test("without a key set, nothing can be updated", async () => {
  const response = await worker.fetch(post({ url: URL_A, ts: TS, sig: SIG }), environment(memoryKv(), ""));
  assert.equal(response.status, 503);
});

test("the update path takes POST only, other paths GET and HEAD only", async () => {
  assert.equal((await worker.fetch(new Request(`${BASE}/__link`), environment())).status, 405);
  assert.equal((await worker.fetch(new Request(`${BASE}/`, { method: "POST", body: "x" }), environment())).status, 405);
});
