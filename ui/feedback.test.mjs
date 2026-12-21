import test from "node:test";
import assert from "node:assert/strict";
import { assertFeedbackRecorded, feedbackArguments } from "./src/feedback.ts";

const digest = "a".repeat(64);
const item = {
  name: "reef-map",
  canonicalId: "skill::reef-map",
  contentSha256: digest,
  state: "candidate",
  provenance: "HOT",
};
const search = { id: "s1", state: "found", query: "reef mapping", items: [item] };

test("acknowledgement accepts structuredContent, text JSON content, and wrapped result", () => {
  const args = feedbackArguments([search], search, item, "useful");
  assert.deepEqual(args, {
    skill: item.canonicalId,
    outcome: "useful",
    tier: "hot",
    query: "reef mapping",
    content_sha256: digest,
  });
  const row = {
    canonical_id: item.canonicalId,
    content_sha256: digest,
    outcome: "useful",
    event: "selected",
    stage: "USAGE",
  };

  assert.doesNotThrow(() => assertFeedbackRecorded({ structuredContent: row }, args));
  assert.doesNotThrow(() =>
    assertFeedbackRecorded({ content: [{ type: "text", text: JSON.stringify(row) }] }, args),
  );
  assert.doesNotThrow(() =>
    assertFeedbackRecorded({ structuredContent: { result: row } }, args),
  );
});

test("acknowledgement rejects errors, skipped writes, malformed text, and mismatched records", () => {
  const args = feedbackArguments([search], search, item, "used");
  const row = {
    canonical_id: item.canonicalId,
    content_sha256: digest,
    outcome: "used",
    event: "selected",
    stage: "USAGE",
  };

  const rejected = [
    { isError: true, structuredContent: row },
    {},
    { content: [{ type: "text", text: "not-json" }] },
    { content: [{ type: "text", text: JSON.stringify({ ...row, skipped: true, reason: "revision_mismatch" }) }] },
    { structuredContent: { ...row, canonical_id: "skill::other" } },
    { structuredContent: { ...row, content_sha256: "b".repeat(64) } },
    { structuredContent: { ...row, outcome: "ignored" } },
    { structuredContent: { ...row, event: "recommended" } },
    { structuredContent: { ...row, stage: "RAW" } },
  ];

  for (const response of rejected) {
    assert.throws(() => assertFeedbackRecorded(response, args));
  }
});
