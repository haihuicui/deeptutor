/**
 * Test-design API client — REST wrappers for the case library plus the
 * WebSocket generation client. Mirrors the backend router
 * ``deeptutor/api/routers/testcase.py``.
 */

import { apiFetch } from "@/shared/api/client";
import { startTaskSocket } from "@/lib/ws-task-client";
import type {
  AnalysisBatch,
  AnalysisRequest,
  CaseLibraryStats,
  CaseModule,
  CaseStep,
  CoverageMatrix,
  GenerationBatch,
  GenerationRequest,
  GenerationSourceRef,
  TestCase,
  TestcaseTask,
  TestPoint,
  TestScenario,
  StreamedScenario,
} from "@/lib/testcase-types";

// ---------------------------------------------------------------------------
// REST: case library
// ---------------------------------------------------------------------------

export interface ListCasesParams {
  module?: string;
  case_type?: string;
  test_category?: string;
  priority?: string;
  status?: string;
  q?: string;
  batch_id?: string;
  analysis_batch_id?: string;
  stale?: boolean;
  point_id?: number;
  limit?: number;
  offset?: number;
}

export async function listCases(
  params: ListCasesParams = {},
): Promise<{ cases: TestCase[]; total: number }> {
  const search = new URLSearchParams();
  for (const [key, value] of Object.entries(params)) {
    if (value !== undefined && value !== "" && value !== false)
      search.set(key, String(value));
  }
  const res = await apiFetch(`/api/testcase/cases?${search.toString()}`);
  if (!res.ok) throw new Error(`list cases failed: ${res.status}`);
  return res.json();
}

export interface CreateCaseInput {
  title: string;
  module?: string;
  case_type?: string;
  test_category?: string;
  priority?: string;
  design_method?: string;
  preconditions?: string;
  steps?: CaseStep[];
  requirement_ref?: string;
}

export async function createCase(input: CreateCaseInput): Promise<number> {
  const res = await apiFetch("/api/testcase/cases", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(input),
  });
  if (!res.ok) throw new Error(`create case failed: ${res.status}`);
  const data = (await res.json()) as { id: number };
  return data.id;
}

export async function updateCase(
  id: number,
  fields: Partial<CreateCaseInput> & { status?: string },
): Promise<TestCase | null> {
  const res = await apiFetch(`/api/testcase/cases/${id}`, {
    method: "PATCH",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(fields),
  });
  if (!res.ok) throw new Error(`update case failed: ${res.status}`);
  const data = (await res.json()) as { updated: boolean; case: TestCase };
  return data.case ?? null;
}

export async function setCasesStatus(
  ids: number[],
  status: "draft" | "adopted" | "archived",
): Promise<number> {
  const res = await apiFetch("/api/testcase/cases/status", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ ids, status }),
  });
  if (!res.ok) throw new Error(`set status failed: ${res.status}`);
  const data = (await res.json()) as { updated: number };
  return data.updated;
}

export async function deleteCases(ids: number[]): Promise<number> {
  const res = await apiFetch("/api/testcase/cases/delete", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ ids }),
  });
  if (!res.ok) throw new Error(`delete cases failed: ${res.status}`);
  const data = (await res.json()) as { deleted: number };
  return data.deleted;
}

export async function listModules(): Promise<CaseModule[]> {
  const res = await apiFetch("/api/testcase/modules");
  if (!res.ok) throw new Error(`list modules failed: ${res.status}`);
  const data = (await res.json()) as { modules: CaseModule[] };
  return data.modules;
}

export async function createModule(name: string): Promise<CaseModule> {
  const res = await apiFetch("/api/testcase/modules", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ name }),
  });
  if (!res.ok) throw new Error(`create module failed: ${res.status}`);
  return res.json();
}

export async function testcaseStats(): Promise<CaseLibraryStats> {
  const res = await apiFetch("/api/testcase/stats");
  if (!res.ok) throw new Error(`stats failed: ${res.status}`);
  return res.json();
}

export async function listBatches(limit = 20): Promise<GenerationBatch[]> {
  const res = await apiFetch(`/api/testcase/batches?limit=${limit}`);
  if (!res.ok) throw new Error(`list batches failed: ${res.status}`);
  const data = (await res.json()) as { batches: GenerationBatch[] };
  return data.batches;
}

// ---------------------------------------------------------------------------
// REST: resource-center picks available as generation sources
// ---------------------------------------------------------------------------

export interface GenerationResources {
  notebooks: Array<{ id: string; name: string; record_count: number }>;
  reading_materials: Array<{ id: string; title: string; format: string }>;
  question_bank_total: number;
  wiki_spaces: Array<{ id: string; name: string; status: string; page_count: number }>;
}

export async function listGenerationResources(): Promise<GenerationResources> {
  const res = await apiFetch("/api/testcase/resources");
  if (!res.ok) throw new Error(`list resources failed: ${res.status}`);
  return res.json();
}

// ---------------------------------------------------------------------------
// REST: analysis batches + test-point review
// ---------------------------------------------------------------------------

export async function listAnalysisBatches(limit = 20): Promise<AnalysisBatch[]> {
  const res = await apiFetch(`/api/testcase/analysis-batches?limit=${limit}`);
  if (!res.ok) throw new Error(`list analysis batches failed: ${res.status}`);
  const data = (await res.json()) as { batches: AnalysisBatch[] };
  return data.batches;
}

export interface AnalysisBatchDetail {
  batch: AnalysisBatch;
  scenarios: TestScenario[];
  coverage: CoverageMatrix;
}

export async function getAnalysisBatch(batchId: string): Promise<AnalysisBatchDetail> {
  const res = await apiFetch(`/api/testcase/analysis-batches/${encodeURIComponent(batchId)}`);
  if (!res.ok) throw new Error(`get analysis batch failed: ${res.status}`);
  return res.json();
}

export async function deleteAnalysisBatch(batchId: string): Promise<boolean> {
  const res = await apiFetch(
    `/api/testcase/analysis-batches/${encodeURIComponent(batchId)}`,
    { method: "DELETE" },
  );
  if (!res.ok) throw new Error(`delete analysis batch failed: ${res.status}`);
  const data = (await res.json()) as { deleted: boolean };
  return data.deleted;
}

export interface ListPointsParams {
  batch_id: string;
  review_status?: string;
  test_category?: string;
  needs_attention?: boolean;
  attention_reason?: string;
  scenario_id?: number;
  q?: string;
  expert_verdict?: string;
  expert_disagrees?: boolean;
  limit?: number;
  offset?: number;
}

export async function listPoints(
  params: ListPointsParams,
): Promise<{ points: TestPoint[]; total: number }> {
  const search = new URLSearchParams();
  for (const [key, value] of Object.entries(params)) {
    if (value !== undefined && value !== "" && value !== false)
      search.set(key, String(value));
  }
  const res = await apiFetch(`/api/testcase/points?${search.toString()}`);
  if (!res.ok) throw new Error(`list points failed: ${res.status}`);
  return res.json();
}

export interface UpdatePointInput {
  title?: string;
  intent?: string;
  module?: string;
  test_category?: string;
  design_methods?: string[];
  priority_suggested?: string;
  scenario_id?: number | null;
  type_payload?: Record<string, unknown>;
  source_quotes?: TestPoint["source_quotes"];
  review_comment?: string;
}

export async function updatePoint(
  id: number,
  fields: UpdatePointInput,
): Promise<TestPoint | null> {
  const res = await apiFetch(`/api/testcase/points/${id}`, {
    method: "PATCH",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(fields),
  });
  if (!res.ok) throw new Error(`update point failed: ${res.status}`);
  const data = (await res.json()) as { updated: boolean; point: TestPoint };
  return data.point ?? null;
}

export async function reviewPoints(
  ids: number[],
  action: "approve" | "reject",
  comment = "",
): Promise<number> {
  const res = await apiFetch("/api/testcase/points/review", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ ids, action, comment }),
  });
  if (!res.ok) throw new Error(`review points failed: ${res.status}`);
  const data = (await res.json()) as { updated: number };
  return data.updated;
}

export interface ExpertReviewRequest {
  batch_id: string;
  point_ids?: number[] | null;
  reviewer: { kind: "partner" | "group"; id: string };
}

/** Start an advisory expert review; attach to the returned task over the
 *  testcase task socket for progress + the terminal summary. */
export async function startExpertReview(
  request: ExpertReviewRequest,
): Promise<{ task_id: string }> {
  const res = await apiFetch("/api/testcase/points/expert-review", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(request),
  });
  if (!res.ok) {
    let detail = `expert review failed: ${res.status}`;
    try {
      const data = (await res.json()) as { detail?: string };
      if (data.detail) detail = data.detail;
    } catch {
      /* keep the status-based message */
    }
    throw new Error(detail);
  }
  return res.json();
}

export interface CreatePointInput {
  batch_id: string;
  scenario_id?: number | null;
  title: string;
  intent?: string;
  module?: string;
  test_category?: string;
  design_methods?: string[];
  priority_suggested?: string;
  type_payload?: Record<string, unknown>;
  source_quotes?: TestPoint["source_quotes"];
}

export async function createPoint(input: CreatePointInput): Promise<TestPoint> {
  const res = await apiFetch("/api/testcase/points", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(input),
  });
  if (!res.ok) throw new Error(`create point failed: ${res.status}`);
  const data = (await res.json()) as { id: number; point: TestPoint };
  return data.point;
}

export async function deletePoints(ids: number[]): Promise<number> {
  const res = await apiFetch("/api/testcase/points/delete", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ ids }),
  });
  if (!res.ok) throw new Error(`delete points failed: ${res.status}`);
  const data = (await res.json()) as { deleted: number };
  return data.deleted;
}

/** Bulk-assign points to a scenario (null → cross-cutting bucket). */
export async function movePoints(ids: number[], scenarioId: number | null): Promise<number> {
  const res = await apiFetch("/api/testcase/points/move", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ ids, scenario_id: scenarioId }),
  });
  if (!res.ok) throw new Error(`move points failed: ${res.status}`);
  const data = (await res.json()) as { moved: number };
  return data.moved;
}

/** Delete every test point of one analysis batch. */
export async function clearPoints(batchId: string): Promise<number> {
  const res = await apiFetch("/api/testcase/points/clear", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ batch_id: batchId }),
  });
  if (!res.ok) throw new Error(`clear points failed: ${res.status}`);
  const data = (await res.json()) as { deleted: number };
  return data.deleted;
}

/** Delete a scenario grouping; its test points become unscoped. */
export async function deleteScenario(scenarioId: number): Promise<boolean> {
  const res = await apiFetch(`/api/testcase/scenarios/${scenarioId}`, {
    method: "DELETE",
  });
  if (!res.ok) throw new Error(`delete scenario failed: ${res.status}`);
  const data = (await res.json()) as { deleted: boolean };
  return data.deleted;
}

export interface SourceSnapshot {
  id: number;
  content_hash: string;
  briefing_text: string;
  source_index: Array<Record<string, unknown>>;
  created_at: number;
}

export async function getSnapshot(id: number): Promise<SourceSnapshot> {
  const res = await apiFetch(`/api/testcase/snapshots/${id}`);
  if (!res.ok) throw new Error(`get snapshot failed: ${res.status}`);
  return res.json();
}

export async function exportAutomation(params: {
  test_category?: string;
  status?: string;
}): Promise<{ cases: Array<Record<string, unknown>>; total: number }> {
  const search = new URLSearchParams();
  if (params.test_category) search.set("test_category", params.test_category);
  if (params.status) search.set("status", params.status);
  const res = await apiFetch(`/api/testcase/export/automation?${search.toString()}`);
  if (!res.ok) throw new Error(`export automation failed: ${res.status}`);
  return res.json();
}

// ---------------------------------------------------------------------------
// REST: task center (registry-owned background runs)
// ---------------------------------------------------------------------------

export async function listTestcaseTasks(
  limit = 20,
): Promise<{ tasks: TestcaseTask[]; running: number }> {
  const res = await apiFetch(`/api/testcase/tasks?limit=${limit}`);
  if (!res.ok) throw new Error(`list tasks failed: ${res.status}`);
  return res.json();
}

/** Re-run a failed/cancelled/finished task with its original request. */
export async function retryTestcaseTask(
  taskId: string,
): Promise<{ task_id: string; status: string }> {
  const res = await apiFetch(`/api/testcase/tasks/${encodeURIComponent(taskId)}/retry`, {
    method: "POST",
  });
  if (!res.ok) throw new Error(`retry task failed: ${res.status}`);
  return res.json();
}

/** Cooperatively cancel a running registry task. */
export async function cancelTestcaseTask(taskId: string): Promise<boolean> {
  const res = await apiFetch(`/api/testcase/tasks/${encodeURIComponent(taskId)}/cancel`, {
    method: "POST",
  });
  if (!res.ok) throw new Error(`cancel task failed: ${res.status}`);
  const data = (await res.json()) as { cancelled: boolean };
  return data.cancelled;
}

// ---------------------------------------------------------------------------
// WS: analysis + generation
// ---------------------------------------------------------------------------

export type GenerationStage =
  | "exploring"
  | "planning"
  | "modeling"
  | "extracting"
  | "generating"
  | "";

export interface GenerationEvent {
  type: string;
  stage?: string;
  content?: string;
  case?: TestCase;
  point?: TestPoint;
  scenarios?: StreamedScenario[];
  index?: number;
  total?: number;
  batch_id?: string;
  analysis_batch_id?: string;
  overview?: string;
  scenario_count?: number;
  point_count?: number;
  needs_attention_count?: number;
  coverage_gaps?: Array<Record<string, unknown>>;
  requested?: number;
  completed?: number;
  failed?: number;
  analysis?: string;
  task_id?: string;
  kind?: "analyze" | "generate" | "expert_review" | "";
  sources?: GenerationSourceRef[];
  /** expert_review_progress fields (spread onto the frame server-side). */
  done?: number;
  point_id?: number;
  verdict?: string;
  reviewer?: { kind: string; id: string; name: string };
  run_id?: string;
  approve?: number;
  reject?: number;
  uncertain?: number;
  failed_point_ids?: number[];
}

export interface GenerationHandlers {
  onTaskId?: (taskId: string, kind: "analyze" | "generate" | "expert_review" | "") => void;
  onCancelled?: (taskId: string) => void;
  onStage?: (stage: GenerationStage, state: "start" | "end") => void;
  onThinking?: (chunk: string) => void;
  onPreface?: (chunk: string) => void;
  onCase?: (testCase: TestCase, index: number, total: number) => void;
  onScenarioMap?: (scenarios: StreamedScenario[]) => void;
  onTestPoint?: (point: TestPoint, index: number, total: number) => void;
  onAnalysisSummary?: (summary: GenerationEvent) => void;
  onNotice?: (message: string) => void;
  onSources?: (sources: GenerationSourceRef[]) => void;
  onBatchSummary?: (summary: GenerationEvent) => void;
  onExpertReviewProgress?: (event: GenerationEvent) => void;
  onExpertReviewSummary?: (summary: GenerationEvent) => void;
  onComplete?: () => void;
  onError?: (message: string) => void;
}

export interface GenerationHandle {
  close: () => void;
}

function startTestcaseSocket(
  path: string,
  request: unknown,
  handlers: GenerationHandlers,
): GenerationHandle {
  return startTaskSocket<GenerationEvent>({
    path,
    request,
    timeoutMessage: "Generation timed out. Please try again.",
    defaultErrorMessage: "Generation failed.",
    onComplete: handlers.onComplete,
    onError: handlers.onError,
    onEvent: (event, finalize) => {
      switch (event.type) {
        case "stage_start":
          handlers.onStage?.((event.stage ?? "") as GenerationStage, "start");
          break;
        case "stage_end":
          handlers.onStage?.((event.stage ?? "") as GenerationStage, "end");
          break;
        case "thinking":
          if (event.content) handlers.onThinking?.(event.content);
          break;
        case "content":
          if (event.content) handlers.onPreface?.(event.content);
          break;
        case "case":
          if (event.case) {
            handlers.onCase?.(event.case, event.index ?? 0, event.total ?? 0);
          }
          break;
        case "scenario_map":
          handlers.onScenarioMap?.(event.scenarios ?? []);
          break;
        case "test_point":
          if (event.point) {
            handlers.onTestPoint?.(event.point, event.index ?? 0, event.total ?? 0);
          }
          break;
        case "analysis_summary":
          handlers.onAnalysisSummary?.(event);
          break;
        case "progress":
          if (event.content) handlers.onNotice?.(event.content);
          break;
        case "sources":
          if (Array.isArray(event.sources) && event.sources.length) {
            handlers.onSources?.(event.sources);
          }
          break;
        case "batch_summary":
          handlers.onBatchSummary?.(event);
          break;
        case "expert_review_progress":
          handlers.onExpertReviewProgress?.(event);
          break;
        case "expert_review_summary":
          handlers.onExpertReviewSummary?.(event);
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
          // status / tool_* — currently not surfaced.
          break;
      }
    },
  });
}

/**
 * Start a generation run over ``/ws/testcase/generate``. The socket closes
 * itself on complete / error; ``close`` aborts client-side.
 */
export function startTestcaseGeneration(
  request: GenerationRequest,
  handlers: GenerationHandlers,
): GenerationHandle {
  return startTestcaseSocket("/ws/testcase/generate", request, handlers);
}

/**
 * Start an analysis run over ``/ws/testcase/analyze`` — requirement →
 * scenario tree → test points (streamed via ``onScenarioMap`` /
 * ``onTestPoint``), ending with ``onAnalysisSummary``.
 */
export function startTestcaseAnalysis(
  request: AnalysisRequest,
  handlers: GenerationHandlers,
): GenerationHandle {
  return startTestcaseSocket("/ws/testcase/analyze", request, handlers);
}

/**
 * Re-attach to a registry-owned task (``/ws/testcase/generate`` accepts
 * ``attach`` for both kinds — the frames are identical). The bus history
 * replays first, so handlers rebuild the full page state.
 */
export function attachTestcaseTask(
  taskId: string,
  handlers: GenerationHandlers,
): GenerationHandle {
  return startTestcaseSocket("/ws/testcase/generate", { attach: taskId }, handlers);
}
