import type { SkillDiscoveryRun, SkillItem } from "./types/activity";

export type FeedbackOutcome = "used" | "useful" | "ignored";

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
  const group = taskRun?.groups?.find((g) => g.items.some((entry) =>
    entry.canonicalId === item.canonicalId && entry.contentSha256 === item.contentSha256));
  return {
    skill: item.canonicalId,
    outcome,
    tier: item.provenance.toLowerCase(),
    query: group?.query ?? (taskRun?.query === "(nessuna query)" ? "" : (taskRun?.query ?? "")),
    content_sha256: item.contentSha256!,
  };
}

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === "object" && value !== null && !Array.isArray(value);
}

function extractFeedbackRecord(result: {
  isError?: boolean;
  structuredContent?: unknown;
  content?: ReadonlyArray<unknown>;
}): Record<string, unknown> | null {
  let value: unknown = result.structuredContent;
  if (!value && Array.isArray(result.content)) {
    const textBlock = result.content.find(
      (entry) => isRecord(entry) && entry.type === "text" && typeof entry.text === "string",
    );
    if (isRecord(textBlock) && typeof textBlock.text === "string") {
      try {
        value = JSON.parse(textBlock.text);
      } catch {
        return null;
      }
    }
  }
  if (isRecord(value) && isRecord(value.result)) {
    value = value.result;
  }
  return isRecord(value) ? value : null;
}

export function assertFeedbackRecorded(
  result: { isError?: boolean; structuredContent?: unknown; content?: ReadonlyArray<unknown> },
  args: NonNullable<ReturnType<typeof feedbackArguments>>,
): void {
  if (!isRecord(result) || result.isError) throw new Error("Registrazione non riuscita");
  const row = extractFeedbackRecord(result);
  if (!row) throw new Error("Conferma del server mancante");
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

export function mergeActivityRun(runs: SkillDiscoveryRun[], incoming: SkillDiscoveryRun): SkillDiscoveryRun[] {
  if (incoming.state === "loaded" && incoming.items.length === 1) {
    const loaded = incoming.items[0];
    const matches = (entry: SkillItem) => !!loaded.canonicalId &&
      /^[a-f0-9]{64}$/.test(loaded.contentSha256 ?? "") &&
      loaded.canonicalId === entry.canonicalId && loaded.contentSha256 === entry.contentSha256 &&
      ["candidate", "selected", "memory_recall", "loaded", "used"].includes(entry.state);
    let index = runs.length - 1;
    while (index >= 0 && (runs[index].state === "loaded" || !runs[index].items.some(matches))) index--;
    if (index >= 0) {
      const prior = runs[index];
      const update = (entry: SkillItem): SkillItem => matches(entry) && entry.state !== "used"
        ? { ...entry, state: "loaded" } : entry;
      const merged = { ...prior, items: prior.items.map(update),
        groups: prior.groups?.map((group) => ({ ...group, items: group.items.map(update) })) };
      return runs.map((run, i) => i === index ? merged : run);
    }
  }
  return [...runs.filter((run) => run.id !== incoming.id), incoming];
}
