/**
 * Web-automation types — mirrors the backend contracts of
 * ``deeptutor/api/routers/webauto.py`` and ``deeptutor/agents/webauto/models.py``.
 */

export type ScriptLanguage = "typescript" | "python";
export type ScriptStatus = "draft" | "validated" | "failed" | "archived";
export type ScriptRunStatus = "passed" | "failed" | "error" | "timeout";
export type ExplorationRunStatus = "running" | "explored" | "consumed" | "failed";
export type BrowserBackendKind = "auto" | "bsk" | "playwright";

export interface WebautoEnvironment {
  bsk: { installed: boolean; browsers_connected: number | null };
  playwright_explore: boolean;
  active_backend: "bsk" | "playwright" | "";
  validation: {
    node: { available: boolean; path: string };
    npm: { available: boolean };
    python_playwright: boolean;
    runner_initialized: boolean;
    chromium_installed: boolean;
    typescript_ready: boolean;
    python_ready: boolean;
  };
}

export interface ElementInfo {
  tag: string;
  role: string;
  name: string;
  text: string;
  selector_candidates: string[];
}

export interface PageObservation {
  url: string;
  title: string;
  elements: ElementInfo[];
  screenshot: string;
  captured_at: number;
}

export interface FlowStep {
  action: string;
  selector: string;
  value: string;
  note: string;
  url_after: string;
}

export interface ExploredFlow {
  name: string;
  start_url: string;
  end_url: string;
  steps: FlowStep[];
}

export interface ExplorationRecord {
  target_url: string;
  backend: string;
  pages: PageObservation[];
  flows: ExploredFlow[];
  notes: string;
}

export interface ExplorationRun {
  id: string;
  target_url: string;
  backend: string;
  objective: string;
  source_kinds: string[];
  config: Record<string, unknown>;
  status: ExplorationRunStatus;
  exploration: ExplorationRecord;
  summary_text: string;
  error: string;
  created_at: number;
  updated_at: number;
}

export interface WebScript {
  id: number;
  title: string;
  module: string;
  target_url: string;
  language: ScriptLanguage;
  content: string;
  notes: string;
  status: ScriptStatus;
  run_id: string;
  point_ids: number[];
  case_ids: number[];
  source_ref: unknown;
  last_run: { status?: ScriptRunStatus; duration_s?: number; at?: number };
  /** Generation-time self-test verdict (delivery gate). */
  self_test_status?: "passed" | "failed" | "skipped" | "";
  /** Why self-test was skipped / failed (empty when passed). */
  self_test_note?: string;
  self_tested_at?: number;
  stale: boolean;
  /** Asset model (v3): owning app / default environment / free-form tags. */
  app_id: number | null;
  env_id: number | null;
  tags: string[];
  /** Current version number (every content change appends a version). */
  version: number;
  /** Only present when listed with ``with_stability=1``. */
  stability?: ScriptStability | null;
  created_at: number;
  updated_at: number;
}

export interface ScriptStability {
  /** Most recent verdicts, oldest → newest. */
  recent: string[];
  pass_rate: number | null;
  flaky: number;
}

export interface ScriptReportTest {
  title: string;
  status: string;
  duration_ms: number;
  error: string;
}

export interface ScriptReport {
  tests: ScriptReportTest[];
  stats: {
    total?: number;
    passed?: number;
    failed?: number;
    skipped?: number;
    duration_ms?: number;
  };
}

export interface WebScriptRun {
  id: number;
  script_id: number;
  status: ScriptRunStatus;
  duration_s: number;
  log_tail: string;
  report: ScriptReport;
  created_at: number;
}

export interface WebautoTask {
  id: string;
  kind: "webauto_explore" | "webauto_generate" | "webauto_setup" | string;
  objective: string;
  status: "queued" | "running" | "completed" | "failed" | "cancelled";
  created_at: number;
  started_at: number | null;
  finished_at: number | null;
  summary: Record<string, unknown>;
  error: string;
  progress: { cases?: number; points?: number; scripts?: number };
  meta: Record<string, unknown>;
}

/** One streamed script (WS ``script`` frame payload, pre-persistence). */
export interface StreamedScript {
  script_key: string;
  title: string;
  module: string;
  target_url: string;
  language: ScriptLanguage;
  content: string;
  notes: string;
  point_ids: number[];
  case_ids: number[];
  metadata: Record<string, unknown>;
}
