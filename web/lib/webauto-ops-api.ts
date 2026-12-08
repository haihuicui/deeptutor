/**
 * Web-automation operations client — the enterprise asset & execution layer.
 *
 * Mirrors ``deeptutor/api/routers/webauto_ops.py``:
 *   应用 (apps) → 环境 (envs) → 测试账号 (credentials)
 *   脚本元数据 / 版本 → 套件 (suites) → 执行 (exec runs) → 报告 / Trace
 *   全局设置 (sandbox / notify channels) / CI tokens
 *
 * The explore / generate sockets and the script CRUD stay in
 * ``webauto-api.ts``; this module only adds the new surfaces.
 */

import { apiFetch } from "@/shared/api/client";
import type { WebScript } from "@/lib/webauto-types";

// ---------------------------------------------------------------------------
// Types
// ---------------------------------------------------------------------------

export type LoginMode = "none" | "form" | "storage_state";

export interface LoginConfig {
  mode: LoginMode;
  /** Login page path relative to the env base URL (form mode). */
  path?: string;
  username_selector?: string;
  password_selector?: string;
  submit_selector?: string;
  success_url_contains?: string;
  success_selector?: string;
}

export interface WaCredential {
  id: number;
  env_id: number;
  label: string;
  username: string;
  has_secret: boolean;
  has_state: boolean;
  state_at: number | null;
  is_default: boolean;
  created_at: number;
  updated_at: number;
}

export interface WaEnv {
  id: number;
  app_id: number;
  name: string;
  base_url: string;
  variables: Record<string, string>;
  login: LoginConfig;
  is_default: boolean;
  created_at: number;
  updated_at: number;
  credentials: WaCredential[];
}

export interface WaApp {
  id: number;
  name: string;
  description: string;
  created_at: number;
  updated_at: number;
  envs: WaEnv[];
  script_count?: number;
}

export interface ScriptVersion {
  id: number;
  script_id: number;
  version: number;
  content: string;
  notes: string;
  source: "generated" | "edit" | "repair" | "restore" | "manual" | string;
  author: string;
  created_at: number;
}

export type ExecStatus = "queued" | "running" | "passed" | "failed" | "error" | "cancelled";
export type ExecItemStatus = ExecStatus | "flaky" | "timeout" | "skipped";

export interface ExecArtifact {
  name: string;
  kind: "screenshot" | "video" | "trace" | "context" | "log" | string;
  size: number;
  attempt: number;
}

export interface ExecReportTest {
  title: string;
  status: string;
  duration_ms: number;
  error: string;
}

export interface ExecItem {
  id: number;
  run_id: string;
  script_id: number;
  script_title: string;
  script_version: number;
  language: string;
  status: ExecItemStatus;
  attempts: number;
  flaky: boolean;
  duration_s: number;
  error: string;
  log_tail: string;
  report: {
    tests?: ExecReportTest[];
    stats?: { total?: number; passed?: number; failed?: number; skipped?: number; duration_ms?: number };
    attempts?: string[];
  };
  artifacts: ExecArtifact[];
  started_at: number | null;
  finished_at: number | null;
}

export interface ExecStats {
  total: number;
  passed: number;
  failed: number;
  error: number;
  flaky: number;
  cancelled: number;
}

export interface ExecRun {
  id: string;
  kind: "script" | "batch" | "suite" | string;
  title: string;
  suite_id: number | null;
  env_id: number | null;
  credential_id: number | null;
  trigger: "manual" | "schedule" | "ci" | "rerun" | string;
  triggered_by: string;
  status: ExecStatus;
  retries: number;
  stats: Partial<ExecStats>;
  error: string;
  created_at: number;
  started_at: number | null;
  finished_at: number | null;
  items?: ExecItem[];
  env?: { id: number; name: string; base_url: string; app_id: number } | null;
  suite?: { id: number; name: string } | null;
  active?: boolean;
  /** Only when listed with ``script_id``: that script's own item. */
  script_item?: { id: number; status: ExecItemStatus; flaky: boolean; duration_s: number; attempts: number } | null;
}

export interface NotifyRule {
  when: "always" | "failure" | "change";
  channel_ids: string[];
}

export interface WaSuite {
  id: number;
  name: string;
  description: string;
  app_id: number | null;
  env_id: number | null;
  credential_id: number | null;
  script_ids: number[];
  tag_filter: string[];
  retries: number;
  schedule_cron: string;
  schedule_enabled: boolean;
  notify: Partial<NotifyRule>;
  owner: { username?: string };
  last_run_id: string | null;
  next_run_at: number | null;
  created_at: number;
  updated_at: number;
  resolved_count: number;
  last_run: ExecRun | null;
}

export interface NotifyChannel {
  id: string;
  name: string;
  type: "wecom" | "dingtalk" | "feishu" | "generic";
  url: string;
}

export interface SandboxSettings {
  mode: "auto" | "on" | "off";
  user: string;
  root: string;
  memory_mb: number;
  cpu_percent: number;
  tasks_max: number;
}

export interface WaSettings {
  max_parallel: number;
  timeout_s: number;
  login_state_ttl_h: number;
  artifacts_keep_days: number;
  public_base_url: string;
  sandbox: SandboxSettings;
  notify_channels: NotifyChannel[];
}

export interface SandboxStatus {
  isolated: boolean;
  user: string;
  root: string;
  reason: string;
  limits: { memory_mb: number; cpu_percent: number; tasks_max: number; timeout_s: number };
  node: boolean;
  typescript_ready: boolean;
  python_ready: boolean;
  chromium_installed: boolean;
}

export interface QueueSnapshot {
  max_parallel: number;
  running_items: number;
  active_runs: string[];
}

export interface WaSettingsResponse {
  settings: WaSettings;
  sandbox: SandboxStatus;
  queue: QueueSnapshot;
  is_admin: boolean;
}

export interface ExecOverview {
  trend: Array<{ date: string; passed: number; failed: number; flaky: number }>;
  top_failing: Array<{ script_id: number; title: string; failed: number; total: number; flaky: number }>;
  scripts_by_status: Record<string, number>;
  recent_runs: ExecRun[];
  total_runs: number;
  apps: number;
  suites: number;
  queue: QueueSnapshot;
  [key: string]: unknown;
}

export interface CiToken {
  id: string;
  name: string;
  prefix: string;
  username: string;
  created_at: number;
  last_used_at: number | null;
}

export interface TraceAction {
  id: string;
  title: string;
  selector: string;
  start: number | null;
  duration_ms: number | null;
  error: string;
  /** sha1 of the screencast frame closest to the action's end. */
  frame: string;
  offset_ms?: number;
}

export interface TraceData {
  context: Record<string, unknown>;
  actions: TraceAction[];
  /** Failed requests first. */
  network: Array<{ method: string; url: string; status: number | null; type: string; time_ms: number }>;
  network_total: number;
  console: Array<{ type: string; text: string; time?: number | null }>;
  /** Number of screencast frames in the trace. */
  frames: number;
  steps?: unknown[];
}

// ---------------------------------------------------------------------------
// Fetch helpers
// ---------------------------------------------------------------------------

async function fail(res: Response, fallback: string): Promise<never> {
  const data = (await res.json().catch(() => ({}))) as { detail?: unknown };
  const detail =
    typeof data.detail === "string"
      ? data.detail
      : Array.isArray(data.detail)
        ? data.detail.map((d) => (d as { msg?: string }).msg).filter(Boolean).join("; ")
        : "";
  throw new Error(detail || `${fallback} (${res.status})`);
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

const BASE = "/api/webauto";

// ---------------------------------------------------------------------------
// Apps / environments / credentials
// ---------------------------------------------------------------------------

export const listApps = () => getJson<{ apps: WaApp[] }>(`${BASE}/apps`, "list apps").then((d) => d.apps);
export const createApp = (body: { name: string; description?: string }) =>
  sendJson<WaApp>("POST", `${BASE}/apps`, body, "create app");
export const updateApp = (id: number, body: { name?: string; description?: string }) =>
  sendJson<WaApp>("PATCH", `${BASE}/apps/${id}`, body, "update app");
export const deleteApp = (id: number) => sendJson<unknown>("DELETE", `${BASE}/apps/${id}`, undefined, "delete app");

export interface EnvInput {
  name: string;
  base_url: string;
  variables?: Record<string, string>;
  login?: LoginConfig;
  is_default?: boolean;
}
export const createEnv = (appId: number, body: EnvInput) =>
  sendJson<WaEnv>("POST", `${BASE}/apps/${appId}/envs`, body, "create environment");
export const updateEnv = (id: number, body: Partial<EnvInput>) =>
  sendJson<WaEnv>("PATCH", `${BASE}/envs/${id}`, body, "update environment");
export const deleteEnv = (id: number) => sendJson<unknown>("DELETE", `${BASE}/envs/${id}`, undefined, "delete environment");

export interface CredentialInput {
  label: string;
  username?: string;
  /** Omit = unchanged, "" = clear (on update). */
  password?: string;
  storage_state?: string;
  is_default?: boolean;
}
export const createCredential = (envId: number, body: CredentialInput) =>
  sendJson<WaCredential>("POST", `${BASE}/envs/${envId}/credentials`, body, "create account");
export const updateCredential = (id: number, body: Partial<CredentialInput>) =>
  sendJson<WaCredential>("PATCH", `${BASE}/credentials/${id}`, body, "update account");
export const deleteCredential = (id: number) =>
  sendJson<unknown>("DELETE", `${BASE}/credentials/${id}`, undefined, "delete account");
export const putStorageState = (id: number, storage_state: string) =>
  sendJson<WaCredential>("PUT", `${BASE}/credentials/${id}/storage-state`, { storage_state }, "upload login state");
export const clearStorageState = (id: number) =>
  sendJson<unknown>("DELETE", `${BASE}/credentials/${id}/storage-state`, undefined, "clear login state");

export interface LoginCheckResult {
  ok: boolean;
  error?: string;
  /** base64 PNG of the landing page (or of the failure). */
  screenshot?: string;
  cookies?: number;
  duration_s: number;
  credential?: WaCredential;
}
export const loginCheck = (id: number) =>
  sendJson<LoginCheckResult>("POST", `${BASE}/credentials/${id}/login-check`, {}, "login check");

// ---------------------------------------------------------------------------
// Scripts (meta / versions / manual create)
// ---------------------------------------------------------------------------

export interface ScriptListQuery {
  q?: string;
  status?: string;
  language?: string;
  app_id?: number | null;
  env_id?: number | null;
  tag?: string;
  run_id?: string;
  sort?: "updated" | "created" | "title" | "status";
  include_archived?: boolean;
  with_stability?: boolean;
  limit?: number;
  offset?: number;
}

export async function queryScripts(query: ScriptListQuery = {}): Promise<{ scripts: WebScript[]; total: number }> {
  const qs = new URLSearchParams();
  for (const [key, value] of Object.entries(query)) {
    if (value === undefined || value === null || value === "") continue;
    qs.set(key, String(value));
  }
  return getJson(`${BASE}/scripts?${qs}`, "list scripts");
}

export const getScript = (id: number) => getJson<WebScript>(`${BASE}/scripts/${id}`, "get script");

export interface ScriptCreateInput {
  title: string;
  language: "typescript" | "python";
  content: string;
  module?: string;
  target_url?: string;
  notes?: string;
  app_id?: number | null;
  env_id?: number | null;
  tags?: string[];
}
export const createScript = (body: ScriptCreateInput) =>
  sendJson<WebScript>("POST", `${BASE}/scripts`, body, "create script");

export const setScriptMeta = (id: number, body: { app_id?: number | null; env_id?: number | null; tags?: string[] }) =>
  sendJson<WebScript>("PATCH", `${BASE}/scripts/${id}/meta`, body, "update script");

export const bulkScriptMeta = (body: {
  ids: number[];
  app_id?: number | null;
  add_tags?: string[];
  remove_tags?: string[];
  status?: string;
}) => sendJson<{ updated: number }>("POST", `${BASE}/scripts/bulk-meta`, body, "bulk update");

export const listTags = () => getJson<{ tags: string[] }>(`${BASE}/tags`, "list tags").then((d) => d.tags);

export const listScriptVersions = (id: number) =>
  getJson<{ versions: ScriptVersion[] }>(`${BASE}/scripts/${id}/versions`, "list versions").then((d) => d.versions);
export const restoreScriptVersion = (id: number, version: number) =>
  sendJson<WebScript>("POST", `${BASE}/scripts/${id}/versions/${version}/restore`, {}, "restore version");

// ---------------------------------------------------------------------------
// Executions
// ---------------------------------------------------------------------------

export const createExecRun = (body: {
  script_ids: number[];
  env_id?: number | null;
  credential_id?: number | null;
  retries?: number;
  title?: string;
}) => sendJson<{ run_id: string }>("POST", `${BASE}/exec/runs`, body, "start execution");

export async function listExecRuns(
  query: { status?: string; suite_id?: number; script_id?: number; limit?: number; offset?: number } = {},
): Promise<{ runs: ExecRun[]; total: number }> {
  const qs = new URLSearchParams();
  for (const [key, value] of Object.entries(query)) {
    if (value === undefined || value === null || value === "") continue;
    qs.set(key, String(value));
  }
  return getJson(`${BASE}/exec/runs?${qs}`, "list executions");
}

export const getExecRun = (id: string) => getJson<ExecRun>(`${BASE}/exec/runs/${encodeURIComponent(id)}`, "get execution");
export const cancelExecRun = (id: string) =>
  sendJson<unknown>("POST", `${BASE}/exec/runs/${encodeURIComponent(id)}/cancel`, {}, "cancel execution");
export const rerunExecRun = (id: string, failed_only = false) =>
  sendJson<{ run_id: string }>("POST", `${BASE}/exec/runs/${encodeURIComponent(id)}/rerun`, { failed_only }, "re-run");
export const deleteExecRuns = (ids: string[]) =>
  sendJson<{ deleted: number }>("POST", `${BASE}/exec/runs/delete`, { ids }, "delete executions");

export function artifactUrl(runId: string, itemId: number, name: string): string {
  return `${BASE}/exec/runs/${encodeURIComponent(runId)}/items/${itemId}/artifacts/${encodeURIComponent(name)}`;
}
export const getTrace = (runId: string, itemId: number, name: string) =>
  getJson<TraceData>(
    `${BASE}/exec/runs/${encodeURIComponent(runId)}/items/${itemId}/trace/${encodeURIComponent(name)}`,
    "load trace",
  );
export function traceResourceUrl(runId: string, itemId: number, name: string, sha1: string): string {
  return `${BASE}/exec/runs/${encodeURIComponent(runId)}/items/${itemId}/trace/${encodeURIComponent(name)}/res/${encodeURIComponent(sha1)}`;
}

export const getExecOverview = (days = 14) => getJson<ExecOverview>(`${BASE}/exec/overview?days=${days}`, "overview");

export const getStability = (ids: number[]) =>
  getJson<{ stability: Record<string, { recent: string[]; pass_rate: number | null; flaky: number }> }>(
    `${BASE}/scripts-stability?ids=${ids.join(",")}`,
    "stability",
  ).then((d) => d.stability);

/** Poll an execution until it leaves queued/running (or the signal aborts). */
export async function waitForExecRun(
  id: string,
  onTick?: (run: ExecRun) => void,
  { intervalMs = 2000, signal }: { intervalMs?: number; signal?: AbortSignal } = {},
): Promise<ExecRun> {
  for (;;) {
    const run = await getExecRun(id);
    onTick?.(run);
    if (run.status !== "queued" && run.status !== "running") return run;
    if (signal?.aborted) return run;
    await new Promise((resolve) => setTimeout(resolve, intervalMs));
  }
}

// ---------------------------------------------------------------------------
// Suites
// ---------------------------------------------------------------------------

export interface SuiteInput {
  name: string;
  description?: string;
  app_id?: number | null;
  env_id?: number | null;
  credential_id?: number | null;
  script_ids?: number[];
  tag_filter?: string[];
  retries?: number;
  schedule_cron?: string;
  schedule_enabled?: boolean;
  notify?: Partial<NotifyRule>;
}

export const listSuites = () => getJson<{ suites: WaSuite[] }>(`${BASE}/suites`, "list suites").then((d) => d.suites);
export const getSuite = (id: number) =>
  getJson<WaSuite & { scripts: Array<Pick<WebScript, "id" | "title" | "module" | "language" | "status" | "tags" | "version" | "app_id">> }>(`${BASE}/suites/${id}`, "get suite");
export const createSuite = (body: SuiteInput) => sendJson<WaSuite>("POST", `${BASE}/suites`, body, "create suite");
export const updateSuite = (id: number, body: Partial<SuiteInput>) =>
  sendJson<WaSuite>("PATCH", `${BASE}/suites/${id}`, body, "update suite");
export const deleteSuite = (id: number) => sendJson<unknown>("DELETE", `${BASE}/suites/${id}`, undefined, "delete suite");
export const runSuite = (id: number, body: { env_id?: number | null; credential_id?: number | null; failed_only?: boolean } = {}) =>
  sendJson<{ run_id: string }>("POST", `${BASE}/suites/${id}/run`, body, "run suite");

// ---------------------------------------------------------------------------
// Settings / notify / CI tokens
// ---------------------------------------------------------------------------

export const getWaSettings = () => getJson<WaSettingsResponse>(`${BASE}/settings`, "load settings");
export const putWaSettings = (patch: Partial<WaSettings>) =>
  sendJson<{ settings: WaSettings }>("PUT", `${BASE}/settings`, patch, "save settings").then((d) => d.settings);
export const testNotify = (channel_id: string) =>
  sendJson<{ ok: boolean; detail: string }>("POST", `${BASE}/settings/notify-test`, { channel_id }, "test notification");

export const listCiTokens = () => getJson<{ tokens: CiToken[] }>(`${BASE}/ci/tokens`, "list tokens").then((d) => d.tokens);
export const createCiToken = (name: string) =>
  sendJson<{ id: string; name: string; token: string }>("POST", `${BASE}/ci/tokens`, { name }, "create token");
export const deleteCiToken = (id: string) =>
  sendJson<unknown>("DELETE", `${BASE}/ci/tokens/${encodeURIComponent(id)}`, undefined, "delete token");
