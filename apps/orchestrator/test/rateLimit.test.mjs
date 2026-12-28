import assert from "node:assert/strict";
import { test } from "node:test";

import { enforceRateLimit, isHeavyRequest } from "../src/rateLimit.ts";

const limiter = (success) => {
  const keys = [];
  return { keys, limit: async ({ key }) => (keys.push(key), { success }) };
};

const request = (path, { method = "POST", ip = "203.0.113.7", origin } = {}) =>
  new Request(`https://api.test${path}`, {
    method,
    headers: {
      ...(ip ? { "cf-connecting-ip": ip } : {}),
      ...(origin ? { origin } : {}),
    },
  });

test("routes that upload or start DSP work are heavy", () => {
  for (const path of [
    "/api/upload",
    "/api/session/abc/process",
    "/api/session/abc/preview/render",
    "/api/projects/p1/dsp/process",
    "/api/projects/p1/jobs/mix",
    "/api/jobs/mix/abc",
    "/api/agent/chat",
  ]) {
    assert.equal(isHeavyRequest("POST", path), true, path);
  }
});

test("polling, playback and saves are not heavy", () => {
  assert.equal(isHeavyRequest("GET", "/api/jobs/mix/abc"), false);
  assert.equal(isHeavyRequest("GET", "/api/session/abc/audio/original"), false);
  assert.equal(isHeavyRequest("PUT", "/api/projects/p1/state"), false);
  assert.equal(isHeavyRequest("POST", "/api/projects/p1/genre"), false);
});

test("a request inside both budgets continues, keyed by client address", async () => {
  const env = { RATE_LIMIT_GENERAL: limiter(true), RATE_LIMIT_HEAVY: limiter(true) };
  assert.equal(await enforceRateLimit(request("/api/upload"), env), null);
  assert.deepEqual(env.RATE_LIMIT_GENERAL.keys, ["203.0.113.7"]);
  assert.deepEqual(env.RATE_LIMIT_HEAVY.keys, ["203.0.113.7"]);
});

test("light requests do not spend the heavy budget", async () => {
  const env = { RATE_LIMIT_GENERAL: limiter(true), RATE_LIMIT_HEAVY: limiter(false) };
  assert.equal(await enforceRateLimit(request("/health", { method: "GET" }), env), null);
  assert.deepEqual(env.RATE_LIMIT_HEAVY.keys, []);
});

test("an exhausted budget answers a 429 the browser can read", async () => {
  for (const env of [
    { RATE_LIMIT_GENERAL: limiter(false), RATE_LIMIT_HEAVY: limiter(true) },
    { RATE_LIMIT_GENERAL: limiter(true), RATE_LIMIT_HEAVY: limiter(false) },
  ]) {
    const response = await enforceRateLimit(
      request("/api/upload", { origin: "https://www.brikmusic.online" }),
      env,
    );
    assert.equal(response.status, 429);
    assert.equal(response.headers.get("retry-after"), "60");
    assert.equal(response.headers.get("access-control-allow-origin"), "*");
    assert.equal(typeof (await response.json()).detail, "string");
  }
});

test("preflights and requests without a client address are never limited", async () => {
  const env = { RATE_LIMIT_GENERAL: limiter(false), RATE_LIMIT_HEAVY: limiter(false) };
  assert.equal(await enforceRateLimit(request("/api/upload", { method: "OPTIONS" }), env), null);
  assert.equal(await enforceRateLimit(request("/api/upload", { ip: null }), env), null);
});

test("a missing or failing limiter lets the request through", async () => {
  assert.equal(await enforceRateLimit(request("/api/upload"), {}), null);
  const broken = { limit: async () => { throw new Error("down"); } };
  assert.equal(await enforceRateLimit(request("/api/upload"), { RATE_LIMIT_GENERAL: broken }), null);
});
