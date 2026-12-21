import { useRef, useState } from "react";
import { Badge } from "@astryxdesign/core/Badge";
import { Button } from "@astryxdesign/core/Button";
import { ChatToolCalls } from "@astryxdesign/core/Chat";
import { Divider } from "@astryxdesign/core/Divider";
import { HStack, VStack } from "@astryxdesign/core/Layout";
import { Spinner } from "@astryxdesign/core/Spinner";
import { Text } from "@astryxdesign/core/Text";
import type { OperationalState, SkillDiscoveryRun, SkillItem } from "../types/activity";
import { feedbackArguments, type FeedbackOutcome } from "../feedback";

const STATE_META: Record<
  OperationalState,
  { label: string; variant: "neutral" | "info" | "success" | "warning" | "error" | "purple" }
> = {
  searching: { label: "Ricerca", variant: "info" },
  memory_recall: { label: "Memoria", variant: "purple" },
  found: { label: "Trovata", variant: "neutral" },
  empty: { label: "Nessun risultato", variant: "neutral" },
  candidate: { label: "Candidata", variant: "neutral" },
  selected: { label: "Selezionata", variant: "info" },
  loaded: { label: "Caricata", variant: "warning" },
  used: { label: "Utilizzata", variant: "success" },
  error_fallback: { label: "Fallback", variant: "error" },
};

function toToolStatus(state: OperationalState): "pending" | "running" | "complete" | "error" {
  if (state === "searching") return "running";
  if (state === "error_fallback") return "error";
  return "complete";
}

interface Props {
  runs: SkillDiscoveryRun[];
  onFeedback?: (run: SkillDiscoveryRun, item: SkillItem, outcome: FeedbackOutcome) => Promise<void>;
}

export function SkillDiscoveryActivity({ runs, onFeedback }: Props) {
  const [feedbackMap, setFeedbackMap] = useState<Record<string, FeedbackOutcome | "pending">>({});
  const sentOrPending = useRef(new Set<string>());
  const [lastFeedbackNote, setLastFeedbackNote] = useState<string>("");

  async function handleFeedback(run: SkillDiscoveryRun, item: SkillItem, outcome: FeedbackOutcome, key: string) {
    if (!onFeedback || sentOrPending.current.has(key)) return;
    sentOrPending.current.add(key);
    setFeedbackMap((prev) => ({ ...prev, [key]: "pending" }));
    setLastFeedbackNote("Invio feedback...");
    try {
      await onFeedback(run, item, outcome);
      setFeedbackMap((prev) => ({ ...prev, [key]: outcome }));
      setLastFeedbackNote(`Feedback registrato per ${item.name}`);
    } catch (error) {
      sentOrPending.current.delete(key);
      setFeedbackMap((prev) => {
        const next = { ...prev };
        delete next[key];
        return next;
      });
      const detail = error instanceof Error && error.message ? `: ${error.message}` : "";
      setLastFeedbackNote(`Feedback non confermato per ${item.name}${detail}`);
    }
  }

  const calls = runs.map((run) => ({
    key: run.id,
    name: "Skill Discovery",
    target: run.query,
    node: run.backend,
    status: toToolStatus(run.state),
    duration: `${Math.round(run.latencyMs)} ms`,
    resultDetail:
      run.state === "searching"
        ? "Ricerca in corso..."
        : run.items.length === 0
        ? "Nessuna skill pertinente"
        : `${run.items.length} skill trovate`,
    errorMessage:
      run.state === "error_fallback"
        ? run.diagnostics?.[0] || "Capability Wiki non disponibile: attivato fallback legacy"
        : undefined,
  }));

  const latest = runs[runs.length - 1];

  return (
    <VStack gap={3}>
      <ChatToolCalls
        calls={calls}
        label={runs.length === 1 ? "Skill Discovery" : `Skill Discovery (${runs.length} ricerche)`}
        defaultIsExpanded={true}
      />

      {latest && (
        <VStack gap={2}>
          {latest.state === "searching" ? (
            <HStack gap={2} align="center">
              <Spinner size="sm" />
              <Text size="sm" color="secondary">
                Ricerca in corso su Capability Wiki e memoria di sessione...
              </Text>
            </HStack>
          ) : latest.items.length === 0 ? (
            <Text size="sm" color="secondary">
              Nessuna skill pertinente trovata per questa richiesta.
            </Text>
          ) : (
            <VStack gap={2}>
              {(latest.groups?.length ? latest.groups : [{ context: "", query: latest.query, items: latest.items }]).map((group, groupIndex) => (
              <VStack key={groupIndex} gap={2}>
              {group.context && <Text size="sm" weight="semibold">{group.context}</Text>}
              {group.items.length === 0 && <Text size="sm" color="secondary">Nessuna nuova skill pertinente.</Text>}
              {group.items.map((item, idx) => {
                const st = STATE_META[item.state];
                const key = `${latest.id}-${item.canonicalId ?? item.name}-${item.contentSha256 ?? ""}`;
                const fb = feedbackMap[key];
                const canFeedback = !!onFeedback && !!feedbackArguments(runs, latest, item, "used");
                return (
                  <VStack key={key} gap={2}>
                    {idx > 0 && <Divider />}
                    <HStack justify="between" align="center" gap={3} wrap="wrap">
                      <VStack gap={1}>
                        <HStack gap={2} align="center" wrap="wrap">
                          <Text size="sm" weight="semibold">
                            {item.name}
                          </Text>
                          <Badge label={item.provenance} variant={item.provenance === "MEM" ? "purple" : "neutral"} />
                          <Badge label={item.status ?? st.label} variant={st.variant} />
                        </HStack>
                        <Text size="sm" color="secondary">
                          {item.reason}
                        </Text>
                      </VStack>
                      {canFeedback && (
                        <HStack gap={1} align="center">
                          {fb === "pending" ? <Spinner size="sm" /> : fb ? (
                            <Badge label={fb === "ignored" ? "Feedback negativo registrato" : "Uso registrato"} variant="neutral" />
                          ) : (
                            <>
                              <Button label="Conferma uso" size="sm" variant="secondary"
                                onClick={() => void handleFeedback(latest, item, "used", key)} />
                              <Button label="Ignora" size="sm" variant="ghost"
                                onClick={() => void handleFeedback(latest, item, "ignored", key)} />
                            </>
                          )}
                        </HStack>
                      )}
                    </HStack>
                  </VStack>
                );
              })}
              </VStack>
              ))}
            </VStack>
          )}

          {latest.workflow && latest.workflow.steps.length > 0 && (
            <VStack gap={2}>
              <Divider />
              <HStack gap={2} align="center" wrap="wrap">
                <Text size="sm" weight="semibold" color="secondary">
                  Workflow {latest.workflow.pattern} (max {latest.workflow.maxSkillsPerStep}/step):
                </Text>
                {latest.workflow.steps.map((step) => (
                  <Badge
                    key={`${latest.id}-wf-${step.skillName}`}
                    label={`${step.role}: ${step.skillName}`}
                    variant={step.matched ? "info" : "neutral"}
                  />
                ))}
              </HStack>
            </VStack>
          )}

          {lastFeedbackNote && (
            <Text size="sm" color="secondary">
              {lastFeedbackNote}
            </Text>
          )}
        </VStack>
      )}
    </VStack>
  );
}
