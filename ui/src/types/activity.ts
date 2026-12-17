export type OperationalState =
  | "searching"
  | "memory_recall"
  | "found"
  | "empty"
  | "candidate"
  | "selected"
  | "loaded"
  | "used"
  | "error_fallback";

export type ProvenanceTier = "HOT" | "PLUGIN" | "WARM" | "COLD" | "MEM" | "LEGACY";

export interface SkillItem {
  name: string;
  provenance: ProvenanceTier;
  state: OperationalState;
  reason: string;
  canonicalId?: string;
  contentSha256?: string | null;
  status?: string;
  matchedDomain?: string | null;
}

export interface WorkflowStep {
  role: string;
  skillName: string;
  matched?: boolean;
}

export interface SkillDiscoveryRun {
  id: string;
  query: string;
  state: OperationalState;
  backend: string;
  latencyMs: number;
  items: SkillItem[];
  groups?: { context: string; query: string; items: SkillItem[] }[];
  workflow?: {
    pattern: string;
    maxSkillsPerStep: number;
    steps: WorkflowStep[];
  };
  diagnostics?: string[];
}
