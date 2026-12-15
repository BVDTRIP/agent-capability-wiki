import test from "node:test";
import assert from "node:assert/strict";
import { feedbackArguments, assertFeedbackRecorded } from "../src/feedback.ts";
const digest = "a".repeat(64);
const item = { name: "reef-map", canonicalId: "skill::reef-map", contentSha256: digest, state: "candidate", provenance: "HOT" };
const search = { id: "s", state: "found", query: "reef mapping", items: [item] };
const loaded = { id: "l", state: "loaded", query: "read_skill(reef-map)", items: [{ ...item, state: "loaded" }] };
test("feedback preserves identity, revision and task", () => {
  const args = feedbackArguments([search, loaded], loaded, loaded.items[0], "used");
  assert.deepEqual(args, { skill: item.canonicalId, content_sha256: digest, query: "reef mapping", outcome: "used", tier: "hot" });
  assert.equal(feedbackArguments([loaded], loaded, loaded.items[0], "used").query, "");
  const other = { ...search, items: [{ ...item, contentSha256: "b".repeat(64) }] };
  assert.equal(feedbackArguments([other, loaded], loaded, loaded.items[0], "used").query, "");
});
test("unverified items cannot submit feedback", () => {
  for (const invalid of [{ ...item, canonicalId: "" }, { ...item, contentSha256: null }, { ...item, state: "error_fallback" }, { ...item, state: "empty" }]) {
    assert.equal(feedbackArguments([search], search, invalid, "used"), null);
  }
});
test("only matching confirmed ledger writes count as successful", () => {
  const args = feedbackArguments([search], search, item, "used");
  const row = { canonical_id: item.canonicalId, content_sha256: digest, outcome: "used", event: "selected", stage: "USAGE" };
  assert.doesNotThrow(() => assertFeedbackRecorded({ structuredContent: row }, args));
  for (const response of [{ isError: true }, {}, { structuredContent: { skipped: true, reason: "telemetry_disabled" } }, { structuredContent: { ...row, content_sha256: "b".repeat(64) } }, { structuredContent: { ...row, outcome: "ignored" } }]) {
    assert.throws(() => assertFeedbackRecorded(response, args));
  }
});
