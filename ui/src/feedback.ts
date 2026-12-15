import type { SkillDiscoveryRun, SkillItem } from "./types/activity";

export type FeedbackOutcome = "used" | "ignored";

export function feedbackArguments(
  runs: SkillDiscoveryRun[],
  run: SkillDiscoveryRun,
  item: SkillItem,
  outcome: FeedbackOutcome,
) {
  if (!item.canonicalId || !/^[a-f0-9]{64}$/.test(item.contentSha256 ?? "") ||
      !["candidate", "selected", "loaded", "used", "memory_recall"].includes(item.state)) {
    return null;
  }
  const taskRun = run.state === "loaded"
    ? [...runs.slice(0, runs.indexOf(run))].reverse().find(
        (prior) => prior.state !== "loaded" && prior.items.some(
          (entry) => entry.canonicalId === item.canonicalId && entry.contentSha256 === item.contentSha256,
        ),
      )
    : run;
  return {
    skill: item.canonicalId,
    outcome,
    tier: item.provenance.toLowerCase(),
    query: taskRun?.query === "(nessuna query)" ? "" : (taskRun?.query ?? ""),
    content_sha256: item.contentSha256!,
  };
}

export function assertFeedbackRecorded(
  result: { isError?: boolean; structuredContent?: unknown },
  args: NonNullable<ReturnType<typeof feedbackArguments>>,
): void {
  if (result.isError) throw new Error("Registrazione non riuscita");
  const value = result.structuredContent;
  if (!value || typeof value !== "object") throw new Error("Conferma del server mancante");
  const row = value as Record<string, unknown>;
  if (row.skipped) throw new Error(
    row.reason === "telemetry_disabled" ? "Telemetria disabilitata" :
    row.reason === "revision_mismatch" ? "Revisione cambiata: ripeti la ricerca" :
    "Skill non verificata",
  );
  if (row.canonical_id !== args.skill || row.content_sha256 !== args.content_sha256 ||
      row.outcome !== args.outcome || row.event !== "selected" || row.stage !== "USAGE") {
    throw new Error("Conferma del server non corrispondente");
  }
}
