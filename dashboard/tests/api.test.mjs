import test from "node:test";
import assert from "node:assert/strict";
import { ApiError, validToken, validUuid, jobPath, workerPath, attemptPath, getMonitoring } from "../src/api.ts";

const token = "tfo_" + "a".repeat(64); // Synthetic fixture only.
const id = "a0000000-0000-4000-9000-000000000001";
const page = { items: [], offset: 0, limit: 15, has_more: false };
const json = (value, status = 200) => new Response(JSON.stringify(value), {
  status, headers: { "content-type": "application/json" },
});

test("operator token and UUID formats are exact", () => {
  assert.equal(validToken(token), true);
  for (const wrong of [token + " ", token.toUpperCase(), "tfo_a", "tf_" + "a".repeat(64)]) {
    assert.equal(validToken(wrong), false);
  }
  assert.equal(validUuid(id), true);
  assert.equal(validUuid(id + "/attempts"), false);
});

test("filter paths and page boundaries preserve backend contract", () => {
  assert.equal(jobPath(15, "DEAD_LETTER", id), "/jobs?limit=15&offset=15&status=DEAD_LETTER&project_id=" + id);
  assert.equal(workerPath(0, "OFFLINE"), "/workers?limit=15&offset=0&health=OFFLINE");
  assert.equal(attemptPath(id), "/jobs/" + id + "/attempts?limit=20&offset=0");
  for (const bad of [-1, 10001, 0.5, NaN]) assert.throws(() => jobPath(bad, "", ""));
  assert.throws(() => jobPath(0, "UNKNOWN", ""));
  assert.throws(() => jobPath(0, "", "invalid"));
  assert.throws(() => workerPath(0, "ACTIVE"));
  assert.throws(() => attemptPath("../overview"));
});

test("GET uses only same-origin monitoring path and authorization header", async () => {
  const result = await getMonitoring(token, jobPath(0, "", ""), undefined, async (url, options) => {
    assert.equal(url, "/api/v1/monitoring/jobs?limit=15&offset=0");
    assert.equal(options.method, "GET");
    assert.equal(options.headers.Authorization, "Bearer " + token);
    assert.equal(options.cache, "no-store");
    assert.equal(options.redirect, "error");
    assert.equal(options.credentials, "omit");
    assert.ok(options.signal instanceof AbortSignal);
    return json(page);
  });
  assert.deepEqual(result, page);
});

test("invalid credential and unrelated paths cannot call fetch", async () => {
  const fail = () => assert.fail("fetch called");
  await assert.rejects(getMonitoring("bad", "/overview", undefined, fail), { status: 401 });
  for (const path of ["https://bad.example", "//bad.example", "/../jobs", "/jobs/../events", "/overview#bad"]) {
    await assert.rejects(getMonitoring(token, path, undefined, fail), /Invalid monitoring path/);
  }
});

test("401 and outage errors do not expose upstream detail", async () => {
  for (const status of [401, 503, 500]) {
    await assert.rejects(getMonitoring(token, "/overview", undefined, async () => json({ secret: token }, status)),
      err => err instanceof ApiError && err.status === status && !err.message.includes(token));
  }
  await assert.rejects(getMonitoring(token, "/overview", undefined, async () => { throw Error(token); }),
    { status: 0, message: "Cannot reach the local API." });
});

test("invalid responses fail instead of showing fabricated empty counts", async () => {
  for (const response of [json([]), json({}), new Response("<html>oops</html>"), json({ items: null, has_more: false }), json({ ...page, items: [null] })]) {
    await assert.rejects(getMonitoring(token, "/jobs", undefined, async () => response), { status: 0 });
  }
  await assert.rejects(getMonitoring(token, "/overview", undefined, async () => json(page)), { status: 0 });
  await assert.rejects(getMonitoring(token, "/overview", undefined, async () =>
    json({ jobs: null, workers: {}, attempts: {}, evaluated_at: "now" })), { status: 0 });
});

test("caller cancellation is propagated", async () => {
  const controller = new AbortController();
  controller.abort();
  await assert.rejects(getMonitoring(token, "/overview", controller.signal, async (_url, options) => {
    options.signal.throwIfAborted();
  }), { name: "AbortError" });
});

test("valid monitoring snapshots match the backend schema, including nullable statistics", async () => {
  const data = {
    evaluated_at: "2026-12-21T08:00:00Z", window_started_at: "2026-12-20T08:00:00Z",
    jobs: { queued: 0, running: 0, retry_wait: 0, succeeded: 0, dead_letter: 0,
      due: 0, scheduled: 0, expired_running: 0, succeeded_24h: 0, dead_letter_24h: 0 },
    workers: { online: 0, offline: 0, stopped: 0 },
    attempts: { finished_24h: 0, succeeded_24h: 0, retryable_24h: 0, mean_success_duration_ms_24h: null },
    mean_submission_to_first_claim_ms_24h: null,
  };
  assert.deepEqual(await getMonitoring(token, "/overview", undefined, async () => json(data)), data);
  const timestamp = data.evaluated_at;
  const job = { id, project_id: id, task_type: "math.sum", status: "RUNNING", priority: 5,
    attempt_count: 1, max_attempts: 3, created_at: timestamp, updated_at: timestamp,
    available_at: timestamp, completed_at: null };
  const worker = { id, name: "test-worker", health: "OFFLINE", shutdown_state: "ACTIVE",
    registered_at: timestamp, last_heartbeat_at: timestamp, heartbeat_age_seconds: 15,
    current_job_id: id, current_job_lease_valid: true };
  const attempt = { id, worker_id: id, attempt_number: 1, started_at: timestamp,
    deadline_at: timestamp, finished_at: null, outcome: null, duration_ms: null };
  for (const [path, payload] of [
    [jobPath(0, "", ""), { ...page, items: [job] }],
    [workerPath(0, ""), { ...page, items: [worker], evaluated_at: timestamp, offline_after_seconds: 15 }],
    [attemptPath(id), { ...page, items: [attempt] }],
  ]) {
    assert.deepEqual(await getMonitoring(token, path, undefined, async () => json(payload)), payload);
  }
});
