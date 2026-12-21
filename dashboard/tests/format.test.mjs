import test from "node:test";
import assert from "node:assert/strict";
import { duration, successRate, dateTime, shortId } from "../src/format.ts";

test("durations preserve zero and distinguish missing observations", () => {
  assert.equal(duration(null), "—");
  assert.equal(duration(NaN), "—");
  assert.equal(duration(0), "0 ms");
  assert.equal(duration(999), "999 ms");
  assert.equal(duration(1000), "1.0 s");
  assert.equal(duration(60000), "1.0 min");
  assert.equal(duration(3600000), "1.0 h");
});
test("success rate excludes waiting jobs and has no invented rate for empty window", () => {
  assert.equal(successRate(0, 0), "—");
  assert.equal(successRate(0, 1), "0.0%");
  assert.equal(successRate(1, 0), "100.0%");
  assert.equal(successRate(3, 1), "75.0%");
});
test("dates and identifiers handle missing values", () => {
  assert.equal(dateTime(null), "—");
  assert.equal(dateTime("not a date"), "—");
  assert.equal(dateTime("2026-12-21T08:00:00Z"), new Date("2026-12-21T08:00:00Z").toLocaleString());
  assert.equal(shortId(null), "—");
  assert.equal(shortId("12345678-1234"), "12345678");
});
