/**
 * API automation (接口自动化) client — mirrors ``deeptutor/api/routers/apiauto.py``.
 *
 *   接口资产 (services / defs / versions / change events / dependency graph)
 *   → 环境配置 + 鉴权配置 → 用例 (DSL / versions / datasets / debug / AI edit)
 *   → 执行 (shared web-automation execution engine) → 失败聚类 / 缺陷草稿
 *   → 智能生成任务 → 治理 (覆盖率 / 不稳定 / 审批 / 审计 / 设置)
 *
 * Apps and environments themselves are shared with web automation
 * (``webauto-ops-api.ts``).
 */

import { apiFetch } from "@/shared/api/client";
import type { ExecItem, ExecRun } from "@/lib/webauto-ops-api";

// ---------------------------------------------------------------------------
// Types
// ---------------------------------------------------------------------------

export interface ApiService {
  id: number;
  app_id: number | null;
  name: string;
  base_path: string;
  description: string;
  owner: string;
  meta: { suggested_url?: string; source_kind?: string; security_schemes?: Record<string, unknown>; envelope?: Envelope | { enabled: false }; business_rules?: string };
  created_at: number;
  updated_at: number;
}

/** Business-success envelope of a service (HTTP 200 + body code, e.g. {code, message, data}). */
export interface Envelope {
  enabled: boolean;
  code_path: string;
  success: (string | number | boolean)[];
  message_path: string;
  data_path: string;
  /** the service reports errors with HTTP 200 + a failure code */
  errors_http_200: boolean;
  /** positive steps without an explicit code assertion get an implicit success check */
  enforce: boolean;
  source?: "manual" | "auto";
  evidence?: { samples?: number; interfaces?: number; with_code?: number; values?: Record<string, number>; http_status?: number[] };
}

export interface EnvelopeDetect {
  envelope: Envelope | null;
  samples: number;
  probed: number;
  description: string;
}

export interface ApiParam {
  name: string;
  in: "query" | "path" | "header" | "cookie" | string;
  required?: boolean;
  schema?: Record<string, unknown>;
  description?: string;
  example?: unknown;
}

export interface ApiDef {
  id: number;
  service_id: number;
  service_name?: string;
  app_id?: number | null;
  method: string;
  path: string;
  operation_id: string;
  summary: string;
  description: string;
  kind: string;
  source: string;
  fingerprint: string;
  status: "active" | "deprecated" | "removed" | string;
  version: number;
  tags: string[];
  params: ApiParam[];
  body: { content_type?: string; schema?: Record<string, unknown>; example?: unknown; required?: boolean };
  responses: Record<string, { description?: string; schema?: Record<string, unknown>; example?: unknown }>;
  security: string[];
  case_count?: number;
  created_at: number;
  updated_at: number;
}

export interface ApiDefDetail extends ApiDef {
  service: ApiService | null;
  cases: { id: number; app_id: number | null; title: string; status: string; last_status: string; source: string }[];
}

export interface DefVersion {
  id: number;
  version: number;
  snapshot: Partial<ApiDef>;
  change_level: string;
  diff: { kind?: string; where?: string; detail?: string; level?: string }[];
  created_at: number;
  import_job_id: number | null;
}

export interface ChangeEntry {
  id: number;
  method: string;
  path: string;
  summary: string;
  level?: "breaking" | "compatible" | "none" | string;
  changes?: { kind?: string; where?: string; detail?: string; level?: string }[];
}

export interface ImportJob {
  id: number;
  app_id: number | null;
  service_id: number | null;
  kind: string;
  filename: string;
  stats: { total?: number; added?: number; changed?: number; removed?: number; unchanged?: number; restored?: number; cases_created?: number; warnings?: string[] };
  changes: {
    added?: ChangeEntry[];
    changed?: ChangeEntry[];
    removed?: ChangeEntry[];
    restored?: ChangeEntry[];
    breaking?: number;
    affected_cases?: AffectedCase[];
  };
  created_by: string;
  created_at: number;
}

export interface AffectedCase {
  id: number;
  title: string;
  status: string;
  def_ids: number[];
}

export interface ImportResult {
  job_id: number;
  service: ApiService;
  stats: ImportJob["stats"];
  changes: ImportJob["changes"];
  case_ids: number[];
  suggested_url: string;
  kind: string;
  warnings: string[];
}

export interface DepGraph {
  nodes: { id: number; key: string; resource: string }[];
  edges: { from: number; to: number; field: string; param: string }[];
}

export type Protection = "normal" | "sensitive" | "production";

export interface EnvConfig {
  env_id: number;
  services: Record<string, string>;
  variables: Record<string, unknown>;
  headers: Record<string, string>;
  protection: Protection | string;
  egress_allow: string[];
  allow_private: boolean;
  qps_limit: number;
  timeout_s: number;
  verify_tls: boolean;
  updated_at: number | null;
  env?: { id: number; name: string; base_url: string; app_id: number };
}

export type AuthKind = "none" | "basic" | "bearer" | "apikey" | "oauth2" | "login";

export interface AuthProfile {
  id: number;
  env_id: number;
  name: string;
  kind: AuthKind | string;
  config: Record<string, unknown>;
  has_secret: boolean;
  secret_keys?: string[];
  ttl_s: number;
  is_default: boolean;
  created_at: number;
  updated_at: number;
}

export type CaseStatus = "draft" | "validated" | "published" | "quarantined" | "archived";

export interface GenMeta {
  category?: "passed" | "repaired" | "case_issue" | "defect" | "blocked" | "env" | "uncertain" | "unvalidated" | string;
  reason?: string;
  design_method?: string;
  confidence?: number;
  expect_basis?: string;
  polarity?: string;
  repair_rounds?: number;
  validated_env?: number | null;
  observed_status?: number | null;
  resolved_by?: string;
}

export interface ApiCase {
  id: number;
  app_id: number | null;
  service_id: number | null;
  title: string;
  kind: "dsl" | "python" | string;
  content?: string;
  tags: string[];
  priority: string;
  status: CaseStatus | string;
  source: "manual" | "rule" | "ai" | "import" | "record" | string;
  requirement_ref: string;
  test_point_ids: number[];
  api_def_ids: number[];
  owner: string;
  version: number;
  last_status: string;
  last_run_at: number | null;
  gen_job_id: string;
  meta: { gen?: GenMeta } & Record<string, unknown>;
  created_at: number;
  updated_at: number;
  /** assertion strength (computed by the server; see quality.py) */
  strength?: AssertionStrength;
}

export type StrengthLevel = "none" | "status" | "business" | "data" | "cross";
export interface AssertionStrength {
  level: StrengthLevel;
  index: number;
  reasons: string[];
  unknown?: boolean;
  /** number of 待确认 expectations (not counted until confirmed) */
  pending?: number;
}

/** Where an expected value comes from (P2-C). */
export type ExpectationSource = "doc" | "requirement" | "request" | "convention" | "example" | "observed" | "reviewed" | "";

export interface CaseExpectation {
  /** "step.assert" index */
  key: string;
  step: string;
  check: Record<string, unknown>;
  source: ExpectationSource | string;
  ref: string;
  pending: boolean;
}

export interface StrengthenProposal {
  case_id: number;
  case_name: string;
  /** verified (re-run passed) | unchanged (nothing to add) | skipped (case failing / not DSL) | failed */
  status: "verified" | "unchanged" | "skipped" | "failed" | string;
  reason?: string;
  detail?: string;
  note?: string;
  before?: AssertionStrength;
  after?: AssertionStrength;
  added?: number;
  pending?: number;
  conflicts?: { step: string; check: Record<string, unknown>; source: string; ref: string; message: string }[];
  notes?: string[];
  content?: string;
  diff?: string;
  base_version?: number;
  verification?: { status?: string; error?: string };
}

export interface StrengthenJob {
  id: string;
  status: "queued" | "running" | "done" | "error" | string;
  error: string;
  tokens_used: number;
  config: { case_ids: number[]; env_id: number };
  stats: {
    total?: number;
    done?: number;
    verified?: number;
    unchanged?: number;
    skipped?: number;
    failed?: number;
    skipped_over_limit?: number;
    proposals?: StrengthenProposal[];
  };
  log: { t: number; level: string; msg: string }[];
}

export interface BusinessRule {
  id: string;
  text: string;
}

/** 409 detail when publishing P0/P1 cases below the publish gate. */
export interface WeakPublishDetail {
  code: "weak_assertions";
  required: StrengthLevel;
  message: string;
  cases: { id: number; title: string; priority: string; strength: StrengthLevel }[];
}

export interface CaseHistoryItem {
  id: number;
  run_id: string;
  status: string;
  flaky: boolean;
  version: number;
  env_id: number | null;
  error: string;
  duration_s: number;
  started_at: number | null;
}

export interface Dataset {
  id: number;
  case_id: number;
  name: string;
  rows: Record<string, unknown>[];
  updated_at?: number;
}

export interface ApiCaseDetail extends ApiCase {
  content: string;
  defs: { id: number; method: string; path: string; summary: string; service_name?: string }[];
  datasets: Dataset[];
  history: CaseHistoryItem[];
  /** main-step assertions with their expectation source (P2-C) */
  expectations?: CaseExpectation[];
}

export interface CaseVersion {
  version: number;
  content: string;
  author: string;
  change_note: string;
  approved_by?: string;
  created_at: number;
}

export interface AssertionResult {
  type: string;
  target?: string;
  op?: string;
  expected?: unknown;
  actual?: unknown;
  passed: boolean;
  skipped?: boolean;
  message?: string;
  /** judged by the service's business success rule */
  envelope?: boolean;
  /** added by the rule (the case itself has no business-code assertion) */
  implicit?: boolean;
}

export interface StepResult {
  id?: number;
  iteration: number;
  phase: "setup" | "step" | "teardown" | string;
  index: number;
  name: string;
  api_def_id: number | null;
  method: string;
  url: string;
  request: { headers?: Record<string, string>; params?: Record<string, unknown>; body?: unknown; body_text?: string };
  response: { status?: number; headers?: Record<string, string>; body?: unknown; text?: string; size?: number; truncated?: boolean };
  timings: { total_ms?: number; [k: string]: number | undefined };
  assertions: AssertionResult[];
  extracted: Record<string, unknown>;
  curl: string;
  status: "passed" | "failed" | "error" | "skipped" | string;
  error_kind: string;
  error: string;
  contract?: string[];
  retried?: number;
}

export interface CaseRunResult {
  status: "passed" | "failed" | "error" | "cancelled" | string;
  error_kind: string;
  error: string;
  issues?: string[];
  steps: StepResult[];
  iterations: number;
  duration_ms: number;
  stats?: { steps: number; passed: number; failed: number; assertions_failed: number };
  variables?: Record<string, unknown>;
  env?: { id: number | null; name: string; services: Record<string, string>; protection: string };
}

export interface FailureCluster {
  id: number;
  run_id: string;
  signature: string;
  title: string;
  category: string;
  item_ids: number[];
  detail: {
    api?: string;
    reason?: string;
    category_label?: string;
    samples?: { item_id: number; case_id: number; title: string; error: string; status: number | null }[];
  };
  ai_summary: string;
  suspected_cause: string;
}

export interface Defect {
  id: number;
  run_id: string;
  item_id: number | null;
  case_id: number | null;
  title: string;
  body_md: string;
  severity: string;
  status: string;
  push_target: string;
  push_result: string;
  created_by: string;
  created_at: number;
}

export interface ApiRun extends ExecRun {
  clusters?: FailureCluster[];
  defects?: Defect[];
}

export type ApiExecItem = ExecItem & { case_type?: string };

export interface CompareResult {
  available: boolean;
  last_pass_item_id?: number;
  last_pass_run_id?: string;
  last_pass_version?: number;
  current_version?: number;
  changes?: { step: string; phase: string; index: number; diff: string[] }[];
}

export interface GenJob {
  id: string;
  app_id: number | null;
  source_kind: string;
  config: GenerateInput & Record<string, unknown>;
  stats: {
    phase?: string;
    total?: number;
    rule?: number;
    ai?: number;
    done?: number;
    passed?: number;
    repaired?: number;
    case_issue?: number;
    defect?: number;
    blocked?: number;
    env?: number;
    uncertain?: number;
    dropped?: number;
    pending_expectations?: number;
    tokens?: number;
    llm_calls?: number;
    cache_hits?: number;
  };
  log: { t: number; level: "info" | "warn" | "error" | string; msg: string }[];
  case_ids: number[];
  tokens_used: number;
  status: "queued" | "running" | "done" | "error" | "cancelled" | string;
  error: string;
  created_by: string;
  created_at: number;
  finished_at: number | null;
  cases?: ApiCase[];
}

/** Whether a failed item may be repaired by AI (P0-B). */
export interface RepairGate {
  repairable: boolean;
  /** request | data | value (repairable) · defect | env | auth | contract | case | unknown (not) */
  kind: string;
  reason: string;
  advice?: string;
}

export interface RepairProposal {
  item_id: number;
  case_id: number;
  case_name: string;
  cluster?: string;
  /** verified (re-run passed) | failed (re-run still failing) | refused (gate) | declined (AI: not a case problem) | skipped */
  status: "verified" | "failed" | "refused" | "declined" | "skipped" | string;
  gate?: RepairGate;
  reason?: string;
  note?: string;
  content?: string;
  diff?: string;
  base_version?: number;
  stale?: boolean;
  verification?: { status?: string; attempt?: number; failed_step?: string; error?: string };
}

export interface RepairJob {
  id: string;
  status: "queued" | "running" | "done" | "error" | string;
  error: string;
  tokens_used: number;
  config: { run_id: string; item_ids: number[]; cluster_id: number | null; env_id: number | null };
  stats: { total?: number; done?: number; verified?: number; refused?: number; failed?: number; skipped_over_limit?: number; proposals?: RepairProposal[] };
  log: { t: number; level: string; msg: string }[];
}

export interface GenerateInput {
  source_kind?: "defs" | "service" | "test_points";
  app_id?: number | null;
  service_id?: number | null;
  def_ids?: number[];
  point_ids?: number[];
  env_id?: number | null;
  strategies?: string[];
  per_api?: number;
  use_rules?: boolean;
  use_ai?: boolean;
  validate?: boolean;
  budget_tokens?: number | null;
  hint?: string;
  repair_rule_cases?: boolean;
}

export interface GeneratePreview {
  defs: number;
  rule_cases: number;
  ai_batches: number;
  estimated_tokens: number;
  budget_tokens: number;
  ai_available: boolean;
}

export interface TestPointBatch {
  id: string;
  title?: string;
  name?: string;
  created_at?: number;
  point_count?: number;
  [k: string]: unknown;
}

export interface TestPoint {
  id: number;
  title: string;
  intent?: string;
  module?: string;
  test_category?: string;
  priority_suggested?: string;
  automation_candidate?: { target?: string; [k: string]: unknown };
  review_status?: string;
  point_key?: string;
  batch_id?: string;
  case_ids: number[];
}

export interface ApiOverview {
  services: number;
  defs_total: number;
  coverage: { covered: number; covered_any: number; total: number; ratio: number | null };
  cases_by_status: Record<string, number>;
  cases_by_source: Record<string, number>;
  cases_total: number;
  flaky: number;
  defects: number;
  trend: { date: string; passed: number; failed: number; error: number; flaky: number }[];
  ai: { jobs: number; tokens: number };
  strength?: { levels: Record<StrengthLevel, number>; weak_core: number; gate_priorities: string[]; pending_cases?: number };
  [k: string]: unknown;
}

export interface CoverageRow {
  id: number;
  method: string;
  path: string;
  summary: string;
  service_name?: string;
  cases: number;
  published: number;
  validated: number;
  last_status: string;
  documented_statuses: string[];
}

export interface FlakyCase {
  id: number;
  title: string;
  status: string;
  runs: number;
  flaky: number;
  flips: number;
  pass_rate?: number;
}

export interface Approval {
  id: number;
  env_id: number;
  requester: string;
  approver: string;
  scope: { case_ids?: number[]; methods?: string[]; all?: boolean };
  reason: string;
  expires_at: number | null;
  status: "pending" | "approved" | "rejected" | "expired" | string;
  created_at: number;
  decided_at: number | null;
}

export interface AuditEntry {
  id: number;
  actor: string;
  action: string;
  target: string;
  detail: Record<string, unknown>;
  at: number;
}

export interface ApiSettings {
  egress_allow: string[];
  ai_job_budget_tokens: number;
  ai_daily_budget_tokens: number;
  repair_rounds: number;
  flaky_window: number;
  auto_quarantine: boolean;
  network_retries: number;
  max_body_bytes: number;
  latency_drift_ratio: number;
  api_parallel: number;
  publish_min_strength: StrengthLevel;
  publish_gate_priorities: string[];
  ai_available?: boolean;
  daily_tokens_used?: number;
}

export interface AiEditProposal {
  content: string;
  diff: string;
  note: string;
  warnings: string[];
  expectations_changed: boolean;
  tokens: number;
}

export interface AnalyzeResult {
  run_id: string;
  analyzed: { cluster_id: number; summary?: string; suspected_cause?: string; confidence?: number; suggestions?: string[]; error?: string }[];
  tokens: number;
}

// ---------------------------------------------------------------------------
// Transport
// ---------------------------------------------------------------------------

/** Error carrying the structured ``detail`` (e.g. DSL issues, expectation change). */
export class ApiAutoError extends Error {
  status: number;
  detail: unknown;
  constructor(message: string, status: number, detail: unknown) {
    super(message);
    this.status = status;
    this.detail = detail;
  }
}

async function fail(res: Response, fallback: string): Promise<never> {
  const data = (await res.json().catch(() => ({}))) as { detail?: unknown };
  const d = data.detail;
  let msg = "";
  if (typeof d === "string") msg = d;
  else if (Array.isArray(d)) msg = d.map((x) => (x as { msg?: string }).msg).filter(Boolean).join("; ");
  else if (d && typeof d === "object" && "message" in d) msg = String((d as { message: unknown }).message);
  throw new ApiAutoError(msg || `${fallback} (${res.status})`, res.status, d);
}

async function getJson<T>(path: string, what: string): Promise<T> {
  const res = await apiFetch(path);
  if (!res.ok) return fail(res, what);
  return res.json() as Promise<T>;
}

async function sendJson<T>(method: string, path: string, body: unknown, what: string): Promise<T> {
  const res = await apiFetch(path, {
    method,
    headers: { "Content-Type": "application/json" },
    body: body === undefined ? undefined : JSON.stringify(body),
  });
  if (!res.ok) return fail(res, what);
  return res.json() as Promise<T>;
}

function qs(params: Record<string, string | number | boolean | null | undefined>): string {
  const q = new URLSearchParams();
  for (const [k, v] of Object.entries(params)) {
    if (v === undefined || v === null || v === "") continue;
    q.set(k, String(v));
  }
  const s = q.toString();
  return s ? `?${s}` : "";
}

const BASE = "/api/apiauto";

// ---------------------------------------------------------------------------
// Assets
// ---------------------------------------------------------------------------

export const importDoc = (body: {
  text?: string;
  url?: string;
  kind?: string;
  app_id?: number | null;
  service_id?: number | null;
  service_name?: string;
  filename?: string;
  create_cases?: boolean;
}) => sendJson<ImportResult>("POST", `${BASE}/import`, body, "import");

export const importRecording = (body: { run_id: string; item_id: number; app_id?: number | null; service_name?: string; create_cases?: boolean }) =>
  sendJson<ImportResult>("POST", `${BASE}/import/recording`, body, "import recording");

export const listServices = (app_id?: number | null) =>
  getJson<{ services: ApiService[] }>(`${BASE}/services${qs({ app_id })}`, "list services").then((d) => d.services);
export const createService = (body: { name: string; app_id?: number | null; base_path?: string; description?: string }) =>
  sendJson<ApiService>("POST", `${BASE}/services`, body, "create service");
export const updateService = (id: number, body: Partial<Pick<ApiService, "name" | "app_id" | "base_path" | "description" | "owner">>) =>
  sendJson<ApiService>("PATCH", `${BASE}/services/${id}`, body, "update service");
export const updateServiceEnvelope = (id: number, envelope: Partial<Envelope> | null) =>
  sendJson<ApiService>("PATCH", `${BASE}/services/${id}`, { envelope }, "update service envelope");
export const detectEnvelope = (id: number, body: { env_id?: number | null; save?: boolean }) =>
  sendJson<EnvelopeDetect>("POST", `${BASE}/services/${id}/envelope/detect`, body, "detect envelope");
export const updateServiceRules = (id: number, business_rules: string) =>
  sendJson<ApiService>("PATCH", `${BASE}/services/${id}`, { business_rules }, "update business rules");
export const getServiceRules = (id: number) =>
  getJson<{ text: string; rules: BusinessRule[] }>(`${BASE}/services/${id}/rules`, "business rules");
export const deleteService = (id: number) => sendJson<unknown>("DELETE", `${BASE}/services/${id}`, undefined, "delete service");

export const listDefs = (q: { service_id?: number | null; app_id?: number | null; q?: string; tag?: string; include_removed?: boolean } = {}) =>
  getJson<{ defs: ApiDef[] }>(`${BASE}/defs${qs(q)}`, "list interfaces").then((d) => d.defs);
export const getDef = (id: number) => getJson<ApiDefDetail>(`${BASE}/defs/${id}`, "get interface");
export const listDefVersions = (id: number) =>
  getJson<{ versions: DefVersion[] }>(`${BASE}/defs/${id}/versions`, "interface versions").then((d) => d.versions);
export const deleteDef = (id: number) => sendJson<unknown>("DELETE", `${BASE}/defs/${id}`, undefined, "delete interface");

export const listChanges = (q: { app_id?: number | null; service_id?: number | null; limit?: number } = {}) =>
  getJson<{ changes: ImportJob[] }>(`${BASE}/changes${qs(q)}`, "list changes").then((d) => d.changes);
export const changeImpact = (jobId: number) =>
  sendJson<{ breaking_def_ids: number[]; affected_cases: AffectedCase[]; touched_cases: AffectedCase[] }>(
    "POST",
    `${BASE}/changes/${jobId}/impact`,
    {},
    "change impact",
  );
export const getGraph = (q: { service_id?: number | null; app_id?: number | null } = {}) =>
  getJson<DepGraph>(`${BASE}/graph${qs(q)}`, "dependency graph");

// ---------------------------------------------------------------------------
// Environment config + auth
// ---------------------------------------------------------------------------

export const getEnvConfig = (envId: number) => getJson<EnvConfig>(`${BASE}/envs/${envId}/config`, "environment config");
export const putEnvConfig = (envId: number, body: Partial<Omit<EnvConfig, "env_id" | "updated_at" | "env">>) =>
  sendJson<EnvConfig>("PUT", `${BASE}/envs/${envId}/config`, body, "save environment config");

export const listAuthProfiles = (envId: number) =>
  getJson<{ profiles: AuthProfile[] }>(`${BASE}/envs/${envId}/auth-profiles`, "auth profiles").then((d) => d.profiles);
export interface AuthProfileInput {
  name: string;
  kind: AuthKind | string;
  config: Record<string, unknown>;
  secrets?: Record<string, string>;
  ttl_s?: number;
  is_default?: boolean;
}
export const createAuthProfile = (envId: number, body: AuthProfileInput) =>
  sendJson<AuthProfile>("POST", `${BASE}/envs/${envId}/auth-profiles`, body, "create auth profile");
export const updateAuthProfile = (id: number, body: Partial<AuthProfileInput>) =>
  sendJson<AuthProfile>("PATCH", `${BASE}/auth-profiles/${id}`, body, "update auth profile");
export const deleteAuthProfile = (id: number) => sendJson<unknown>("DELETE", `${BASE}/auth-profiles/${id}`, undefined, "delete auth profile");
export const testAuthProfile = (id: number) =>
  sendJson<{ ok: boolean; error?: string; duration_ms?: number; injects?: { headers: Record<string, string>; params: Record<string, string>; cookies: Record<string, string> }; expires_at?: number | null }>(
    "POST",
    `${BASE}/auth-profiles/${id}/test`,
    {},
    "test auth profile",
  );

// ---------------------------------------------------------------------------
// Cases
// ---------------------------------------------------------------------------

export interface CaseQuery {
  app_id?: number | null;
  service_id?: number | null;
  status?: string;
  source?: string;
  tag?: string;
  q?: string;
  def_id?: number | null;
  gen_job_id?: string;
  /** none | status | business | data | cross, or "weak" (below business) */
  strength?: string;
  limit?: number;
  offset?: number;
}
export const listCases = (q: CaseQuery = {}) => getJson<{ cases: ApiCase[]; total: number }>(`${BASE}/cases${qs({ ...q })}`, "list cases");
export const getCase = (id: number) => getJson<ApiCaseDetail>(`${BASE}/cases/${id}`, "get case");
export const decideExpectations = (id: number, body: { action: "confirm" | "reject"; keys?: string[]; note?: string }) =>
  sendJson<ApiCaseDetail>("POST", `${BASE}/cases/${id}/expectations`, body, "review expectations");
export const startStrengthen = (case_ids: number[], env_id: number) =>
  sendJson<{ job_id: string }>("POST", `${BASE}/cases/strengthen`, { case_ids, env_id }, "start AI strengthening");
export const getStrengthenJob = (jobId: string) =>
  getJson<StrengthenJob>(`${BASE}/strengthen/jobs/${encodeURIComponent(jobId)}`, "strengthening job");
export interface CaseInput {
  title?: string;
  content: string;
  kind?: string;
  app_id?: number | null;
  service_id?: number | null;
  tags?: string[];
  priority?: string;
  status?: string;
  requirement_ref?: string;
}
export const createCase = (body: CaseInput) => sendJson<ApiCase>("POST", `${BASE}/cases`, body, "create case");
export const updateCase = (
  id: number,
  body: Partial<CaseInput> & { change_note?: string; confirm_expectation_change?: boolean; test_point_ids?: number[]; force_publish?: boolean },
) => sendJson<ApiCaseDetail>("PATCH", `${BASE}/cases/${id}`, body, "save case");
export const deleteCases = (ids: number[]) => sendJson<{ deleted: number }>("POST", `${BASE}/cases/delete`, { ids }, "delete cases");
export const bulkCaseStatus = (ids: number[], status: string, force_publish = false) =>
  sendJson<{ updated: number }>("POST", `${BASE}/cases/bulk-status`, { ids, status, force_publish }, "update status");
export const listCaseVersions = (id: number) =>
  getJson<{ versions: CaseVersion[] }>(`${BASE}/cases/${id}/versions`, "case versions").then((d) => d.versions);
export const rollbackCase = (id: number, version: number) =>
  sendJson<ApiCaseDetail>("POST", `${BASE}/cases/${id}/rollback`, { version }, "rollback");
export const debugCase = (id: number, body: { env_id?: number | null; content?: string; row_index?: number | null; dataset_id?: number | null }) =>
  sendJson<CaseRunResult>("POST", `${BASE}/cases/${id}/debug`, body, "debug run");
export const debugAdhoc = (body: { content: string; env_id?: number | null }) =>
  sendJson<CaseRunResult>("POST", `${BASE}/debug`, body, "debug run");
export const validateDsl = (content: string) =>
  sendJson<{ ok: boolean; issues: string[]; warnings?: string[] }>("POST", `${BASE}/validate-dsl`, { content }, "validate");
export const createDataset = (caseId: number, body: { name: string; rows: Record<string, unknown>[] }) =>
  sendJson<Dataset>("POST", `${BASE}/cases/${caseId}/datasets`, body, "create dataset");
export const updateDataset = (id: number, body: { name: string; rows: Record<string, unknown>[] }) =>
  sendJson<Dataset>("PUT", `${BASE}/datasets/${id}`, body, "save dataset");
export const deleteDataset = (id: number) => sendJson<unknown>("DELETE", `${BASE}/datasets/${id}`, undefined, "delete dataset");
export const aiEditCase = (id: number, instruction: string) =>
  sendJson<AiEditProposal>("POST", `${BASE}/cases/${id}/ai-edit`, { instruction }, "AI edit");
export const listApiTags = () => getJson<{ tags: string[] }>(`${BASE}/tags`, "list tags").then((d) => d.tags);

// ---------------------------------------------------------------------------
// Executions
// ---------------------------------------------------------------------------

export const createApiRun = (body: { case_ids: number[]; env_id?: number | null; retries?: number; title?: string }) =>
  sendJson<{ run_id: string }>("POST", `${BASE}/runs`, body, "start execution");
export const listApiRuns = (q: { status?: string; limit?: number; offset?: number } = {}) =>
  getJson<{ runs: ApiRun[]; total: number }>(`${BASE}/runs${qs(q)}`, "list executions");
export const getApiRun = (id: string) => getJson<ApiRun>(`${BASE}/runs/${encodeURIComponent(id)}`, "get execution");
export const junitUrl = (id: string) => `${BASE}/runs/${encodeURIComponent(id)}/junit`;
export const analyzeRun = (id: string) => sendJson<AnalyzeResult>("POST", `${BASE}/runs/${encodeURIComponent(id)}/analyze`, {}, "analyse failures");
export const reclusterRun = (id: string) =>
  sendJson<{ clusters: FailureCluster[] }>("POST", `${BASE}/runs/${encodeURIComponent(id)}/recluster`, {}, "cluster failures");
export const repairGates = (id: string) =>
  getJson<{ items: Record<string, RepairGate> }>(`${BASE}/runs/${encodeURIComponent(id)}/repair/gates`, "repair gates").then((d) => d.items);
export const startRepair = (id: string, body: { item_ids?: number[]; cluster_id?: number | null; env_id?: number | null } = {}) =>
  sendJson<{ job_id: string }>("POST", `${BASE}/runs/${encodeURIComponent(id)}/repair`, body, "start AI repair");
export const getRepairJob = (jobId: string) => getJson<RepairJob>(`${BASE}/repair/jobs/${encodeURIComponent(jobId)}`, "repair job");
export const getItemSteps = (itemId: number) =>
  getJson<{ steps: StepResult[] }>(`${BASE}/items/${itemId}/steps`, "step results").then((d) => d.steps);
export const compareItem = (itemId: number) => getJson<CompareResult>(`${BASE}/items/${itemId}/compare`, "compare");

export const defectFromItem = (run_id: string, item_id: number) =>
  sendJson<Defect>("POST", `${BASE}/defects/from-item`, { run_id, item_id }, "create defect");
export const listDefects = (run_id = "") =>
  getJson<{ defects: Defect[] }>(`${BASE}/defects${qs({ run_id })}`, "list defects").then((d) => d.defects);
export const updateDefect = (id: number, body: Partial<Pick<Defect, "title" | "body_md" | "severity" | "status">>) =>
  sendJson<Defect>("PATCH", `${BASE}/defects/${id}`, body, "save defect");
export const pushDefect = (id: number, target = "webhook") =>
  sendJson<{ ok: boolean; reason?: string; target: string }>("POST", `${BASE}/defects/${id}/push`, { target }, "push defect");

// ---------------------------------------------------------------------------
// Generation
// ---------------------------------------------------------------------------

export const startGenerate = (body: GenerateInput) => sendJson<{ job_id: string }>("POST", `${BASE}/generate`, body, "start generation");
export const previewGenerate = (body: GenerateInput) =>
  sendJson<GeneratePreview>("POST", `${BASE}/generate/preview`, body, "estimate generation");
export const listGenJobs = (limit = 30) =>
  getJson<{ jobs: GenJob[] }>(`${BASE}/generate/jobs${qs({ limit })}`, "list generation jobs").then((d) => d.jobs);
export const getGenJob = (id: string) => getJson<GenJob>(`${BASE}/generate/jobs/${encodeURIComponent(id)}`, "get generation job");
export const cancelGenJob = (id: string) =>
  sendJson<unknown>("POST", `${BASE}/generate/jobs/${encodeURIComponent(id)}/cancel`, {}, "cancel generation");
export const resolveUncertain = (case_id: number, decision: "accept_actual" | "keep_expectation" | "discard", note = "") =>
  sendJson<ApiCaseDetail>("POST", `${BASE}/generate/resolve`, { case_id, decision, note }, "resolve");
export const listTestPointBatches = () =>
  getJson<{ batches: TestPointBatch[]; error?: string }>(`${BASE}/test-point-batches`, "test point batches").then((d) => d.batches);
export const listTestPoints = (batch_id: string, only_api = true) =>
  getJson<{ points: TestPoint[]; total: number }>(`${BASE}/test-points${qs({ batch_id, only_api })}`, "test points");

// ---------------------------------------------------------------------------
// Governance
// ---------------------------------------------------------------------------

export const getApiOverview = (days = 14) => getJson<ApiOverview>(`${BASE}/overview${qs({ days })}`, "overview");
export const getCoverage = (app_id?: number | null) =>
  getJson<{ total: number; covered: number; ratio: number | null; defs: CoverageRow[] }>(`${BASE}/coverage${qs({ app_id })}`, "coverage");
export const getFlaky = () => getJson<{ cases: FlakyCase[]; window: number }>(`${BASE}/flaky`, "flaky cases");
export const listApprovals = (env_id?: number | null) =>
  getJson<{ approvals: Approval[] }>(`${BASE}/approvals${qs({ env_id })}`, "approvals").then((d) => d.approvals);
export const requestApproval = (body: { env_id: number; reason: string; hours?: number; case_ids?: number[]; methods?: string[]; all?: boolean }) =>
  sendJson<{ id: number }>("POST", `${BASE}/approvals`, body, "request approval");
export const decideApproval = (id: number, approve: boolean) =>
  sendJson<unknown>("POST", `${BASE}/approvals/${id}/decide`, { approve }, "decide approval");
export const listAudit = (limit = 200) => getJson<{ entries: AuditEntry[] }>(`${BASE}/audit${qs({ limit })}`, "audit log").then((d) => d.entries);
export const getApiSettings = () => getJson<ApiSettings>(`${BASE}/settings`, "API automation settings");
export const putApiSettings = (body: Partial<ApiSettings>) => sendJson<ApiSettings>("PUT", `${BASE}/settings`, body, "save settings");
