/**
 * Test-design domain types — the frontend contract for the intelligent
 * testing surface. Mirrors ``deeptutor/agents/testcase/models.py`` and the
 * v2 test-point review system (``docs/design/test-point-review-design.md``).
 */

export const CASE_TYPES = [
  "functional",
  "boundary",
  "exception",
  "scenario",
  "ui",
  "api",
  "performance",
  "security",
] as const;

export type TestCaseType = (typeof CASE_TYPES)[number];

/**
 * Execution channel — who runs the test downstream. Orthogonal to the
 * design methods; the v2 taxonomy replaces the channel-like legacy types.
 */
export const TEST_CATEGORIES = [
  "functional",
  "ui",
  "api",
  "performance",
  "security",
] as const;
export type TestCategory = (typeof TEST_CATEGORIES)[number];

export const AUTOMATION_TARGETS = [
  "playwright_web",
  "api",
  "performance",
  "security",
  "manual",
] as const;
export type AutomationTarget = (typeof AUTOMATION_TARGETS)[number];

export const PRIORITIES = ["P0", "P1", "P2", "P3"] as const;
export type CasePriority = (typeof PRIORITIES)[number];

export const DESIGN_METHODS = [
  "equivalence",
  "boundary_value",
  "scenario",
  "error_guessing",
  "state_transition",
  "decision_table",
] as const;
export type DesignMethod = (typeof DESIGN_METHODS)[number];

/** Generation source kinds — mirrors SourceKind in the backend. */
export const SOURCE_KINDS = [
  "natural_language",
  "requirement_text",
  "knowledge_base",
  "openapi",
  "existing_cases",
  "notebook",
  "question_bank",
  "reading_material",
  "book",
  "chat_history",
  "attachment",
  "llm_wiki",
] as const;
export type SourceKind = (typeof SOURCE_KINDS)[number];

/**
 * A lightweight reference to the material the generator actually consulted —
 * streamed over WS (``sources`` events) and persisted on each case under
 * ``metadata.source_refs``.
 */
export interface GenerationSourceRef {
  type?: string;
  title?: string;
  kb_name?: string;
  page?: number | string;
  chunk_id?: string;
  score?: number;
  url?: string;
}

/** One verbatim excerpt anchoring a test point to its source material. */
export interface SourceQuote {
  quote: string;
  source_kind?: string;
  source_title?: string;
  locator?: { page?: number | string; section?: string; char_range?: [number, number] } & Record<
    string,
    unknown
  >;
  match?: { verified?: boolean; method?: string; score?: number; offset?: number | null };
}

/** A case-level traceability entry (assembled server-side from quotes). */
export interface RequirementRef extends SourceQuote {
  verified?: boolean;
  point_id?: number | null;
  point_title?: string;
}

export interface CaseStep {
  action: string;
  expected: string;
}

export interface TestCase {
  /** Present once persisted; generated cards carry ``case_id`` instead. */
  id?: number;
  case_id?: string;
  title: string;
  module: string;
  case_type: TestCaseType | string;
  test_category?: TestCategory | string;
  priority: CasePriority | string;
  design_method: DesignMethod | string;
  preconditions: string;
  steps: CaseStep[];
  requirement_ref: string;
  requirement_refs?: RequirementRef[];
  type_payload?: Record<string, unknown>;
  point_ids?: number[];
  test_points?: TestPoint[];
  stale?: boolean;
  source?: string;
  /** JSON-encoded ``metadata.source_refs`` — kept for raw round-trips. */
  source_ref?: string;
  metadata?: { source_refs?: GenerationSourceRef[]; [k: string]: unknown };
  status?: "draft" | "adopted" | "archived";
  batch_id?: string;
  created_at?: number;
  updated_at?: number;
}

// ---------------------------------------------------------------------------
// Test points (review system)
// ---------------------------------------------------------------------------

export const POINT_REVIEW_STATUSES = [
  "pending",
  "approved",
  "rejected",
  "edited",
  "added_manual",
  "auto_approved",
] as const;
export type PointReviewStatus = (typeof POINT_REVIEW_STATUSES)[number];

/** A Partner / Partner Group's advisory verdict on a test point. Written by
 *  the expert-review task; never influences review_status on its own. */
export interface ExpertReview {
  verdict: "approve" | "reject" | "uncertain" | string;
  comment: string;
  reviewer_kind: "partner" | "group" | string;
  reviewer_id: string;
  reviewer_name: string;
  reviewed_at: number;
  run_id: string;
  /** Group runs only: per-member verdicts behind the aggregate. */
  members?: { partner_id: string; name: string; verdict: string }[];
}

export interface TestScenario {
  id: number;
  batch_id: string;
  scenario_key: string;
  name: string;
  module: string;
  flow_kind: "main" | "alternate" | "exception" | string;
  actors: string[];
  main_flow: string;
  edge_flows: string[];
  sort: number;
}

/**
 * Scenario outline streamed live over WS from the modeling stage — mirrors
 * ``ScenarioOutline.to_dict()`` in the backend (no persistence fields yet).
 */
export interface StreamedScenario {
  scenario_key: string;
  name: string;
  module?: string;
  flow_kind?: "main" | "alternate" | "exception" | string;
  actors?: string[];
  main_flow?: string;
  edge_flows?: string[];
}

export interface TestPoint {
  id: number;
  batch_id: string;
  scenario_id: number | null;
  point_key: string;
  title: string;
  intent: string;
  module: string;
  test_category: TestCategory | string;
  design_methods: string[];
  priority_suggested: string;
  type_payload: Record<string, unknown>;
  automation_candidate?: { target?: string; confidence?: number };
  source_quotes: SourceQuote[];
  quote_status: "verified" | "partial" | "unverified" | "manual" | string;
  confidence: number;
  needs_attention: boolean;
  /** Why the point needs attention — validator-computed reason codes. */
  attention_reasons?: string[];
  dedup_group?: number | null;
  review_status: PointReviewStatus | string;
  review_comment?: string;
  origin?: Partial<TestPoint> | null;
  /** Advisory expert verdict (Partner / Partner Group); human gate untouched. */
  ai_review?: ExpertReview | null;
  stale?: boolean;
  version?: number;
  created_at?: number;
  updated_at?: number;
}

export interface AnalysisBatch {
  id: string;
  objective: string;
  source_kinds: string[];
  config: Record<string, unknown>;
  scenario_map: unknown[];
  status: "running" | "points_ready" | "consumed" | "failed" | string;
  source_snapshot_id: number | null;
  error?: string;
  point_count?: number;
  pending_count?: number;
  review_counts?: Record<string, number>;
  needs_attention_count?: number;
  stale_count?: number;
  /** Full-batch point counts per scenario ("none" = unscoped). */
  scenario_counts?: Record<string, number>;
  created_at: number;
  updated_at: number;
}

export interface CoverageGap {
  scenario_id: number;
  scenario_name: string;
  test_category: string;
}

export interface CoverageMatrix {
  matrix: Array<{
    scenario_id: number;
    scenario_name: string;
    module: string;
    cells: Record<string, number>;
  }>;
  unscoped: Record<string, number>;
  gaps: CoverageGap[];
  /** Categories with ≥1 point in the batch — gaps are only flagged within these. */
  categories_in_scope?: string[];
}

export interface GenerationSource {
  kind: SourceKind;
  /** Plain text for the text kinds; a structured object for resource picks. */
  payload: string | Record<string, unknown>;
}

export interface GenerationRequest {
  objective: string;
  sources: GenerationSource[];
  count: number;
  case_types: string[];
  per_type_counts: Record<string, number>;
  priority: string;
  /** Review mode: generate only from these approved points. */
  analysis_batch_id?: string;
  point_ids?: number[];
  cases_per_point?: number;
  /** Attach to an existing registry task instead of starting a new one. */
  attach?: string;
}

export interface AnalysisRequest {
  objective: string;
  sources: GenerationSource[];
  count: number;
  case_types: string[];
  priority: string;
  reuse_cached?: boolean;
}

export interface CaseLibraryStats {
  total: number;
  by_type: Record<string, number>;
  by_category?: Record<string, number>;
  by_priority: Record<string, number>;
  by_status: Record<string, number>;
  stale_count?: number;
  module_count: number;
}

export interface CaseModule {
  id: number | null;
  name: string;
  parent_id: number | null;
  case_count: number;
}

export interface GenerationBatch {
  id: string;
  objective: string;
  source_kinds: string[];
  requested: number;
  completed: number;
  analysis: string;
  analysis_batch_id?: string;
  point_ids?: number[];
  mode?: "direct" | "review";
  created_at: number;
}

/** A registry-owned background task (analysis or generation run). */
export interface TestcaseTask {
  id: string;
  kind: "analyze" | "generate" | "wiki";
  objective: string;
  status: "queued" | "running" | "completed" | "failed" | "cancelled";
  created_at: number;
  started_at?: number | null;
  finished_at?: number | null;
  summary?: Record<string, unknown>;
  error?: string;
  progress?: { cases?: number; points?: number };
  meta?: Record<string, unknown>;
}

/** Per-category accent colors (static classes so Tailwind's JIT picks them up). */
export const CATEGORY_ACCENT: Record<TestCategory, string> = {
  functional: "bg-blue-500",
  ui: "bg-cyan-500",
  api: "bg-emerald-500",
  performance: "bg-orange-500",
  security: "bg-red-600",
};

/** Per-type accent colors (legacy 8-value taxonomy, kept for old rows). */
export const CASE_TYPE_ACCENT: Record<TestCaseType, string> = {
  functional: "bg-blue-500",
  boundary: "bg-amber-500",
  exception: "bg-rose-500",
  scenario: "bg-violet-500",
  ui: "bg-cyan-500",
  api: "bg-emerald-500",
  performance: "bg-orange-500",
  security: "bg-red-600",
};

export const PRIORITY_TONE: Record<
  CasePriority,
  "danger" | "warning" | "info" | "neutral"
> = {
  P0: "danger",
  P1: "warning",
  P2: "info",
  P3: "neutral",
};
