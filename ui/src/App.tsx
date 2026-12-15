import { useEffect, useRef, useState } from "react";
import { App as McpApp, applyDocumentTheme, applyHostStyleVariables } from "@modelcontextprotocol/ext-apps";
import { Button } from "@astryxdesign/core/Button";
import { Divider } from "@astryxdesign/core/Divider";
import { Heading } from "@astryxdesign/core/Heading";
import { HStack, VStack } from "@astryxdesign/core/Layout";
import { Section } from "@astryxdesign/core/Section";
import { Text } from "@astryxdesign/core/Text";
import { Theme } from "@astryxdesign/core/theme";
import { neutralTheme } from "@astryxdesign/theme-neutral";
import { SkillDiscoveryActivity } from "./components/SkillDiscoveryActivity";
import type { SkillDiscoveryRun, SkillItem } from "./types/activity";
import { feedbackArguments, assertFeedbackRecorded, type FeedbackOutcome } from "./feedback";

const FALLBACK_SCENARIOS: Record<string, { label: string; runs: SkillDiscoveryRun[] }> = {
  unified: {
    label: "Ricerca + Memoria",
    runs: [
      {
        id: "run-1",
        query: "scrivi un piano di implementazione dettagliato prima di toccare codice",
        state: "used",
        backend: "capability-wiki",
        latencyMs: 164,
        items: [
          { name: "writing-plans", provenance: "PLUGIN", state: "used", reason: "Piano strutturato pre-codice (superpowers)" },
          { name: "executing-plans", provenance: "WARM", state: "loaded", reason: "Alias IT: piano di implementazione" },
          { name: "memoria-ia-locale", provenance: "MEM", state: "memory_recall", reason: "Contesto di sessione collegato" },
          { name: "brainstorming", provenance: "PLUGIN", state: "candidate", reason: "Complementare dal workflow plan-and-execute" },
        ],
        workflow: {
          pattern: "plan-and-execute",
          maxSkillsPerStep: 1,
          steps: [
            { role: "1. requisiti", skillName: "brainstorming", matched: false },
            { role: "2. piano", skillName: "writing-plans", matched: true },
            { role: "3. esegui", skillName: "executing-plans", matched: true },
            { role: "4. verifica", skillName: "verification-before-completion", matched: false },
          ],
        },
      },
    ],
  },
  single: {
    label: "Singola skill",
    runs: [
      {
        id: "run-single",
        query: "togli il tono artificiale da questo paragrafo",
        state: "used",
        backend: "capability-wiki",
        latencyMs: 112,
        items: [
          { name: "no-ai-slop", provenance: "HOT", state: "used", reason: "Match diretto su editing umano e anti-slop" },
        ],
      },
    ],
  },
  empty: {
    label: "Vuoto",
    runs: [
      {
        id: "run-empty",
        query: "protocollo proprietario inesistente xyz-999",
        state: "empty",
        backend: "capability-wiki",
        latencyMs: 96,
        items: [],
      },
    ],
  },
  fallback: {
    label: "Fallback",
    runs: [
      {
        id: "run-fallback",
        query: "instrada task con indice temporaneamente bloccato",
        state: "error_fallback",
        backend: "legacy-fallback",
        latencyMs: 210,
        diagnostics: ["CAPABILITY_WIKI_UNAVAILABLE: attivato fallback legacy-skill-router"],
        items: [
          { name: "skill-router", provenance: "LEGACY", state: "error_fallback", reason: "Risolto tramite fallback legacy" },
        ],
      },
    ],
  },
};

export function App() {
  const [liveRuns, setLiveRuns] = useState<SkillDiscoveryRun[]>([]);
  const [activeKey, setActiveKey] = useState<string>("unified");
  const mcpRef = useRef<McpApp | null>(null);

  useEffect(() => {
    // Only connect MCP Apps bridge when embedded inside an iframe host
    if (window.parent === window) return;
    const app = new McpApp({ name: "Skill Discovery", version: "1.0.0" });
    mcpRef.current = app;

    app.onhostcontextchanged = (ctx) => {
      if (ctx.theme) applyDocumentTheme(ctx.theme);
      if (ctx.styles?.variables) applyHostStyleVariables(ctx.styles.variables);
    };

    app.ontoolresult = (result) => {
      const sc = result?.structuredContent as { run?: SkillDiscoveryRun } | undefined;
      if (sc?.run) {
        setLiveRuns((prev) => [...prev.filter((r) => r.id !== sc.run!.id), sc.run!]);
      }
    };

    app.connect().catch(() => {
      mcpRef.current = null;
    });
  }, []);

  async function handleFeedback(run: SkillDiscoveryRun, item: SkillItem, outcome: FeedbackOutcome) {
    const args = feedbackArguments(liveRuns, run, item, outcome);
    if (!args || !mcpRef.current) throw new Error("Feedback non disponibile");
    const result = await mcpRef.current.callServerTool({ name: "record_skill_feedback", arguments: args });
    assertFeedbackRecorded(result, args);
  }

  const isLive = liveRuns.length > 0;
  const isPreview = window.parent === window;
  const runs = isLive ? liveRuns : isPreview ? FALLBACK_SCENARIOS[activeKey].runs : [];

  return (
    <Theme theme={neutralTheme}>
      <Section padding={3}>
        <VStack gap={3}>
          {!isLive && isPreview && (
            <>
              <VStack gap={1}>
                <Heading level={2}>Skill Discovery — Anteprima dimostrativa</Heading>
                <Text size="sm" color="secondary">
                  Dati dimostrativi, nessun feedback inviato.
                </Text>
              </VStack>
              <HStack gap={2} wrap="wrap">
                {Object.entries(FALLBACK_SCENARIOS).map(([key, cfg]) => (
                  <Button
                    key={key}
                    label={cfg.label}
                    size="sm"
                    variant={activeKey === key ? "primary" : "secondary"}
                    onClick={() => setActiveKey(key)}
                  />
                ))}
              </HStack>
              <Divider />
            </>
          )}

          {!isLive && !isPreview && <Text size="sm" color="secondary">In attesa dei risultati della ricerca.</Text>}
          <SkillDiscoveryActivity runs={runs} onFeedback={isLive ? handleFeedback : undefined} />
        </VStack>
      </Section>
    </Theme>
  );
}
