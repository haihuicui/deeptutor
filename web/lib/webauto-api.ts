/**
 * Web-automation API client — REST wrappers for exploration runs + the
 * script library, plus the WebSocket explore/generate clients. Mirrors the
 * backend router ``deeptutor/api/routers/webauto.py``.
 */

import { apiFetch } from "@/shared/api/client";
import { startTaskSocket } from "@/lib/ws-task-client";
import type { GenerationSource } from "@/lib/testcase-types";
import type {
  BrowserBackendKind,
  ExplorationRecord,
  ExplorationRun,
  ScriptLanguage,
  StreamedScript,
  WebautoEnvironment,
  WebautoTask,
  WebScript,
  WebScriptRun,
} from "@/lib/webauto-types";

// ---------------------------------------------------------------------------
// REST: environment
// ---------------------------------------------------------------------------

export async function getWebautoEnvironment(): Promise<WebautoEnvironment> {
  const res = await apiFetch("/api/webauto/environment");
  if (!res.ok) throw new Error(`environment probe failed: ${res.status}`);
  return res.json();
}

export async function setupWebautoEnvironment(): Promise<{ task_id: string; status: string }> {
  const res = await apiFetch("/api/webauto/environment/setup", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({}),
  });
  if (!res.ok) throw new Error(`environment setup failed: ${res.status}`);
  return res.json();
}

// ---------------------------------------------------------------------------
// REST: browser connection (BrowserSkill pairing, devices, daemon)
// ---------------------------------------------------------------------------

export type BrowserConnectionState = "connected" | "offline" | "not_paired";

export interface BrowserDevice {
  id?: string;
  device_id?: string;
  browser_id?: string;
  kind?: string;
  label?: string;
  activated_at?: number | string | null;
  last_seen_at?: number | string;
  platform?: string;
  version?: string;
  [key: string]: unknown;
}

export interface BrowserConnectionSettings {
  mode: "local" | "remote";
  public_url: string;
  listen: string;
  tls_cert: string;
  tls_key: string;
}

export interface BrowserConnectionStatus {
  enabled: boolean;
  state: BrowserConnectionState;
  daemon: {
    running: boolean;
    version?: string;
    protocol?: string;
    pid?: number;
    uptime_secs?: number;
    browsers_connected?: number;
    browsers?: Array<Record<string, unknown>>;
    error?: string;
  };
  devices: BrowserDevice[];
  settings: BrowserConnectionSettings;
  min_extension_version: string;
  extension_stores: { chrome: string; edge: string };
}

export async function getBrowserConnection(): Promise<BrowserConnectionStatus> {
  const res = await apiFetch("/api/webauto/browser/connection");
  if (!res.ok) throw new Error(`browser connection failed: ${res.status}`);
  return res.json();
}

export async function updateBrowserSettings(
  patch: Partial<BrowserConnectionSettings>,
): Promise<BrowserConnectionSettings> {
  const res = await apiFetch("/api/webauto/browser/settings", {
    method: "PUT",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(patch),
  });
  if (!res.ok) {
    const data = (await res.json().catch(() => ({}))) as { detail?: string };
    throw new Error(data.detail || `update settings failed: ${res.status}`);
  }
  return res.json();
}

export async function restartBrowserDaemon(): Promise<{
  daemon: BrowserConnectionStatus["daemon"];
  settings: BrowserConnectionSettings;
}> {
  const res = await apiFetch("/api/webauto/browser/daemon/restart", { method: "POST" });
  if (!res.ok) {
    const data = (await res.json().catch(() => ({}))) as { detail?: string };
    throw new Error(data.detail || `daemon restart failed: ${res.status}`);
  }
  return res.json();
}

export async function pairBrowserConnection(): Promise<{
  pairing_link: string;
  expires_in: number;
}> {
  const res = await apiFetch("/api/webauto/browser/pair", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({}),
  });
  if (!res.ok) {
    const data = (await res.json().catch(() => ({}))) as { detail?: string };
    throw new Error(data.detail || `pairing failed: ${res.status}`);
  }
  return res.json();
}

export async function revokeBrowserConnection(input: {
  device_id?: string;
  all?: boolean;
}): Promise<{ revoked: boolean }> {
  const res = await apiFetch("/api/webauto/browser/revoke", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ device_id: input.device_id ?? "", all: input.all ?? false }),
  });
  if (!res.ok) {
    const data = (await res.json().catch(() => ({}))) as { detail?: string };
    throw new Error(data.detail || `revoke failed: ${res.status}`);
  }
  return res.json();
}

// ---------------------------------------------------------------------------
// REST: exploration runs
// ---------------------------------------------------------------------------

export async function listExplorationRuns(limit = 20): Promise<ExplorationRun[]> {
  const res = await apiFetch(`/api/webauto/runs?limit=${limit}`);
  if (!res.ok) throw new Error(`list runs failed: ${res.status}`);
  const data = (await res.json()) as { runs: ExplorationRun[] };
  return data.runs;
}

export async function getExplorationRun(runId: string): Promise<ExplorationRun> {
  const res = await apiFetch(`/api/webauto/runs/${encodeURIComponent(runId)}`);
  if (!res.ok) throw new Error(`get run failed: ${res.status}`);
  return res.json();
}

export async function deleteExplorationRun(runId: string): Promise<boolean> {
  const res = await apiFetch(`/api/webauto/runs/${encodeURIComponent(runId)}`, {
    method: "DELETE",
  });
  if (!res.ok) throw new Error(`delete run failed: ${res.status}`);
  const data = (await res.json()) as { deleted: boolean };
  return data.deleted;
}

// ---------------------------------------------------------------------------
// REST: script library
// ---------------------------------------------------------------------------

export interface ListScriptsParams {
  status?: string;
  language?: string;
  run_id?: string;
  q?: string;
  limit?: number;
  offset?: number;
}

export async function listScripts(
  params: ListScriptsParams = {},
): Promise<{ scripts: WebScript[]; total: number }> {
  const search = new URLSearchParams();
  for (const [key, value] of Object.entries(params)) {
    if (value !== undefined && value !== "") search.set(key, String(value));
  }
  const res = await apiFetch(`/api/webauto/scripts?${search.toString()}`);
  if (!res.ok) throw new Error(`list scripts failed: ${res.status}`);
  return res.json();
}

export async function updateScript(
  id: number,
  fields: Partial<Pick<WebScript, "title" | "module" | "notes" | "content" | "status">> & {
    version_source?: "edit" | "repair";
    version_notes?: string;
  },
): Promise<WebScript | null> {
  const res = await apiFetch(`/api/webauto/scripts/${id}`, {
    method: "PATCH",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(fields),
  });
  if (!res.ok) throw new Error(`update script failed: ${res.status}`);
  const data = (await res.json()) as { updated: boolean; script: WebScript };
  return data.script ?? null;
}

export async function deleteScripts(ids: number[]): Promise<number> {
  const res = await apiFetch("/api/webauto/scripts/delete", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ ids }),
  });
  if (!res.ok) throw new Error(`delete scripts failed: ${res.status}`);
  const data = (await res.json()) as { deleted: number };
  return data.deleted;
}

export async function listScriptRuns(scriptId: number): Promise<WebScriptRun[]> {
  const res = await apiFetch(`/api/webauto/scripts/${scriptId}/runs`);
  if (!res.ok) throw new Error(`list script runs failed: ${res.status}`);
  const data = (await res.json()) as { runs: WebScriptRun[] };
  return data.runs;
}

/** Validation is asynchronous (R1): the server queues an execution and
 *  returns its id at once — poll ``getExecRun(run_id)`` for the verdict. */
export interface ValidateResult {
  run_id: string;
  script: WebScript;
}

export async function validateScript(
  scriptId: number,
  opts: { env_id?: number | null; credential_id?: number | null } = {},
): Promise<ValidateResult> {
  const qs = new URLSearchParams();
  if (opts.env_id) qs.set("env_id", String(opts.env_id));
  if (opts.credential_id) qs.set("credential_id", String(opts.credential_id));
  const suffix = qs.size ? `?${qs}` : "";
  const res = await apiFetch(`/api/webauto/scripts/${scriptId}/validate${suffix}`, { method: "POST" });
  if (res.status === 409) {
    const data = (await res.json().catch(() => ({}))) as { detail?: string };
    throw new Error(data.detail || "Validation environment is not ready.");
  }
  if (!res.ok) throw new Error(`validate script failed: ${res.status}`);
  return res.json();
}

export interface RepairSuggestion {
  content: string;
  notes: string;
  issues: string[];
}

/** AI self-healing: propose a fix from the latest failed run (not applied). */
export async function repairScript(
  scriptId: number,
  from: { run_id?: string; item_id?: number } = {},
): Promise<RepairSuggestion> {
  const qs = new URLSearchParams();
  if (from.run_id && from.item_id != null) {
    qs.set("run_id", from.run_id);
    qs.set("item_id", String(from.item_id));
  }
  const suffix = qs.size ? `?${qs}` : "";
  const res = await apiFetch(`/api/webauto/scripts/${scriptId}/repair${suffix}`, { method: "POST" });
  if (!res.ok) {
    const data = (await res.json().catch(() => ({}))) as { detail?: string };
    throw new Error(data.detail || `repair failed: ${res.status}`);
  }
  const data = (await res.json()) as { suggestion: RepairSuggestion };
  return data.suggestion;
}

export function scriptExportUrl(scriptId: number): string {
  return `/api/webauto/scripts/${scriptId}/export`;
}

export async function exportScriptsZip(ids: number[]): Promise<Blob> {
  const res = await apiFetch("/api/webauto/scripts/export", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ ids }),
  });
  if (!res.ok) throw new Error(`export scripts failed: ${res.status}`);
  return res.blob();
}

// ---------------------------------------------------------------------------
// REST: task center
// ---------------------------------------------------------------------------

export async function listWebautoTasks(
  limit = 20,
): Promise<{ tasks: WebautoTask[]; running: number }> {
  const res = await apiFetch(`/api/webauto/tasks?limit=${limit}`);
  if (!res.ok) throw new Error(`list tasks failed: ${res.status}`);
  return res.json();
}

export async function cancelWebautoTask(taskId: string): Promise<boolean> {
  const res = await apiFetch(`/api/webauto/tasks/${encodeURIComponent(taskId)}/cancel`, {
    method: "POST",
  });
  if (!res.ok) throw new Error(`cancel task failed: ${res.status}`);
  const data = (await res.json()) as { cancelled: boolean };
  return data.cancelled;
}

export async function retryWebautoTask(
  taskId: string,
): Promise<{ task_id: string; status: string }> {
  const res = await apiFetch(`/api/webauto/tasks/${encodeURIComponent(taskId)}/retry`, {
    method: "POST",
  });
  if (!res.ok) throw new Error(`retry task failed: ${res.status}`);
  return res.json();
}

// ---------------------------------------------------------------------------
// WS: explore + generate
// ---------------------------------------------------------------------------

export type WebautoStage =
  | "exploring"
  | "planning"
  | "generating"
  | "self_testing"
  | "setup"
  | "";

export interface WebautoEvent {
  type: string;
  stage?: string;
  content?: string;
  task_id?: string;
  kind?: string;
  // exploration frame
  exploration?: ExplorationRecord;
  summary?: string;
  // script frame
  script?: StreamedScript;
  index?: number;
  total?: number;
  // terminal frames
  run_id?: string;
  backend?: string;
  summary_text?: string;
  scripts?: WebScript[];
  count?: number;
  /** Scripts that failed / skipped the generation-time self-test (not delivered). */
  rejected?: Array<{
    id: number;
    title: string;
    language: string;
    self_test_status: "passed" | "failed" | "skipped" | "";
    self_test_note: string;
  }>;
  self_test?: { passed: number; rejected: number };
  exploration_run_id?: string;
  ok?: boolean;
  environment?: WebautoEnvironment["validation"];
  // sources frame
  sources?: Array<Record<string, unknown>>;
  // forwarded trace metadata (tool_call / tool_result carry the live step)
  metadata?: {
    label?: string;
    tool?: string;
    trace_kind?: string;
    args?: Record<string, unknown>;
    frame?: string;
    frame_run?: string;
    url?: string;
    ok?: boolean;
  };
}

/** One browser action of a live exploration (X3 step view). */
export interface LiveStep {
  tool: string;
  args: Record<string, unknown>;
  result?: string;
  ok?: boolean;
  url?: string;
  /** Screenshot URL taken right after the action (headless backend only). */
  frameUrl?: string;
  at: number;
}

export interface WebautoHandlers {
  onTaskId?: (taskId: string, kind: string) => void;
  onStage?: (stage: WebautoStage, state: "start" | "end") => void;
  onThinking?: (chunk: string) => void;
  onContent?: (chunk: string) => void;
  onNotice?: (message: string) => void;
  onExploration?: (record: ExplorationRecord, summary: string) => void;
  onScript?: (script: StreamedScript, index: number, total: number) => void;
  onToolCall?: (tool: string, args: Record<string, unknown>) => void;
  onToolResult?: (tool: string, result: string, meta: NonNullable<WebautoEvent["metadata"]>) => void;
  onExplored?: (event: WebautoEvent) => void;
  onGenerated?: (event: WebautoEvent) => void;
  onCancelled?: (taskId: string) => void;
  onComplete?: () => void;
  onError?: (message: string) => void;
}

export interface WebautoHandle {
  close: () => void;
}

/** Environment targeting (E1–E3): with ``env_id`` the server builds the
 *  target from ``env.base_url + start_path`` and logs in with the account. */
export interface EnvTarget {
  env_id?: number;
  credential_id?: number;
  start_path?: string;
}

export interface ExploreRequest extends EnvTarget {
  target_url: string;
  backend?: BrowserBackendKind;
  objective?: string;
  sources?: GenerationSource[];
  language?: string;
}

export interface GenerateRequest extends EnvTarget {
  target_url?: string;
  exploration_run_id?: string;
  point_ids?: number[];
  objective?: string;
  sources?: GenerationSource[];
  script_language?: ScriptLanguage;
  num_scripts?: number;
  backend?: BrowserBackendKind;
  language?: string;
}

function startWebautoSocket(
  path: string,
  request: unknown,
  handlers: WebautoHandlers,
): WebautoHandle {
  return startTaskSocket<WebautoEvent>({
    path,
    request,
    timeoutMessage: "Task timed out. Please try again.",
    defaultErrorMessage: "Task failed.",
    onComplete: handlers.onComplete,
    onError: handlers.onError,
    onEvent: (event, finalize) => {
      switch (event.type) {
        case "stage_start":
          handlers.onStage?.((event.stage ?? "") as WebautoStage, "start");
          break;
        case "stage_end":
          handlers.onStage?.((event.stage ?? "") as WebautoStage, "end");
          break;
        case "thinking":
          if (event.content) handlers.onThinking?.(event.content);
          break;
        case "content":
          if (event.content) handlers.onContent?.(event.content);
          break;
        case "progress":
          if (event.content) handlers.onNotice?.(event.content);
          break;
        case "exploration":
          if (event.exploration) {
            handlers.onExploration?.(event.exploration, event.summary ?? "");
          }
          break;
        case "script":
          if (event.script) {
            handlers.onScript?.(event.script, event.index ?? 0, event.total ?? 0);
          }
          break;
        case "tool_call":
          handlers.onToolCall?.(event.content ?? "", event.metadata?.args ?? {});
          break;
        case "tool_result":
          handlers.onToolResult?.(event.metadata?.tool ?? "", event.content ?? "", event.metadata ?? {});
          break;
        case "explored":
          handlers.onExplored?.(event);
          break;
        case "generated":
          handlers.onGenerated?.(event);
          break;
        case "cancelled":
          if (event.task_id) handlers.onCancelled?.(event.task_id);
          finalize("error", "cancelled");
          break;
        case "complete":
          finalize("complete");
          break;
        case "error":
          finalize("error", event.content);
          break;
        case "task_id":
          if (event.task_id) handlers.onTaskId?.(event.task_id, event.kind ?? "");
          break;
        default:
          break;
      }
    },
  });
}

/** Start an exploration run over ``/ws/webauto/explore``. */
export function startWebautoExplore(
  request: ExploreRequest,
  handlers: WebautoHandlers,
): WebautoHandle {
  return startWebautoSocket("/ws/webauto/explore", request, handlers);
}

/** Start a generation run over ``/ws/webauto/generate`` (all three modes). */
export function startWebautoGenerate(
  request: GenerateRequest,
  handlers: WebautoHandlers,
): WebautoHandle {
  return startWebautoSocket("/ws/webauto/generate", request, handlers);
}

/** Re-attach to a registry-owned task (bus history replays first). */
export function attachWebautoTask(
  taskId: string,
  kind: "webauto_explore" | "webauto_generate",
  handlers: WebautoHandlers,
): WebautoHandle {
  const path = kind === "webauto_explore" ? "/ws/webauto/explore" : "/ws/webauto/generate";
  return startWebautoSocket(path, { attach: taskId }, handlers);
}
