/**
 * App automation (App 自动化) client — mirrors ``deeptutor/services/appauto`` (zhice-api 2.31 port).
 *
 *   助手 / 节点（接入我的电脑、自检、动作） → 设备（手机 / 模拟器）
 *   → 移动端工程（Maestro 流程，版本） → 环境与密钥 → 计划 / 执行（证据、实时画面）
 *   → 设备会话（网页上一步一步操作手机） → 靶场应用「但问商城」
 *
 * Every endpoint answers ``{success, data}``; errors ``{success: false, message, code?}``.
 */
import { apiFetch } from "@/shared/api/client";

export const AA_BASE = "/api/appauto";

export type Json = any;

export class AppAutoError extends Error {
  status: number;
  code: string;
  body: Json;
  constructor(message: string, status: number, code = "", body: Json = null) {
    super(message);
    this.status = status;
    this.code = code;
    this.body = body;
  }
}

async function parse<T>(res: Response): Promise<T> {
  const text = await res.text();
  let body: Json = null;
  try {
    body = text ? JSON.parse(text) : null;
  } catch {
    body = text;
  }
  if (!res.ok || (body && typeof body === "object" && body.success === false)) {
    const msg =
      (body && typeof body === "object" && (body.message || body.error || (typeof body.detail === "string" ? body.detail : ""))) ||
      `HTTP ${res.status}`;
    throw new AppAutoError(String(msg), res.status, (body && body.code) || "", body);
  }
  return (body && typeof body === "object" && "data" in body ? body.data : body) as T;
}

export function aaUrl(path: string, params?: Record<string, string | number | boolean | undefined | null>): string {
  const q = new URLSearchParams();
  for (const [k, v] of Object.entries(params || {})) if (v !== undefined && v !== null && v !== "") q.set(k, String(v));
  const qs = q.toString();
  return `${AA_BASE}${path}${qs ? `?${qs}` : ""}`;
}

export async function aaGet<T = Json>(path: string, params?: Record<string, string | number | boolean | undefined | null>): Promise<T> {
  return parse<T>(await apiFetch(aaUrl(path, params)));
}

export async function aaSend<T = Json>(method: string, path: string, body?: unknown): Promise<T> {
  return parse<T>(
    await apiFetch(aaUrl(path), {
      method,
      headers: body === undefined ? undefined : { "Content-Type": "application/json" },
      body: body === undefined ? undefined : JSON.stringify(body),
    }),
  );
}

export async function aaBlob(path: string): Promise<Blob> {
  const res = await apiFetch(aaUrl(path));
  if (!res.ok) throw new AppAutoError(`HTTP ${res.status}`, res.status);
  return res.blob();
}

export function errText(e: unknown, fallback = "Failed"): string {
  if (e instanceof Error && e.message) return e.message;
  return fallback;
}

// ---------------------------------------------------------------- nodes, pairing, devices
export const listNodes = () => aaGet<Json>("/v1/nodes");
export const createNode = (body: { name: string; labels?: string[] }) => aaSend("POST", "/v1/nodes", body);
export const updateNode = (id: string, body: Json) => aaSend("PUT", `/v1/nodes/${id}`, body);
export const deleteNode = (id: string) => aaSend("DELETE", `/v1/nodes/${id}`);
export const nodeAssist = (id: string) => aaGet(`/v1/nodes/${id}/assist`);
export const nodeAction = (id: string, body: { type: string; serial?: string; tools?: string[] }) => aaSend("POST", `/v1/nodes/${id}/actions`, body);
export const nodeProbes = (id: string) => aaGet(`/v1/nodes/${id}/probes`);
export const newPairing = (body: Json = {}) => aaSend("POST", "/v1/node/pairings", body);
export const getPairing = (id: string) => aaGet(`/v1/node/pairings/${id}`);
export const approvePairing = (id: string, body: Json) => aaSend("POST", `/v1/node/pairings/${id}/approve`, body);
export const rejectPairing = (id: string) => aaSend("POST", `/v1/node/pairings/${id}/reject`);
export const nodeRelease = () => aaGet("/v1/node/release");
export const listDevices = () => aaGet<Json[]>("/v1/devices");
export const updateDevice = (id: string, body: Json) => aaSend("PUT", `/v1/devices/${id}`, body);
export const deleteDevice = (id: string) => aaSend("DELETE", `/v1/devices/${id}`);
export const sampleRun = (deviceId: string) => aaSend("POST", "/v1/mobile/sample-run", { device_id: deviceId });

// ---------------------------------------------------------------- projects
export const listProjects = (params: Json = {}) => aaGet<Json>("/v1/projects", { kind: "mobile", page_size: 200, ...params });
export const getProject = (id: string) => aaGet(`/v1/projects/${id}`);
export const updateProject = (id: string, body: Json) => aaSend("PUT", `/v1/projects/${id}`, body);
export const deleteProject = (id: string) => aaSend("DELETE", `/v1/projects/${id}`);
export const restoreProject = (id: string) => aaSend("POST", `/v1/projects/${id}/restore`);
export const archiveProject = (id: string, on: boolean) => aaSend("POST", `/v1/projects/${id}/${on ? "archive" : "unarchive"}`);
export const listVersions = (id: string) => aaGet<Json>(`/v1/projects/${id}/versions`);
export const getVersion = (id: string, seq: number) => aaGet(`/v1/projects/${id}/versions/${seq}`);
export const versionFile = (id: string, seq: number, path: string) => aaGet(`/v1/projects/${id}/versions/${seq}/file`, { path });
export const uploadMobileProject = (body: { name: string; files: { path: string; content: string }[]; message?: string; project_id?: string }) =>
  aaSend("POST", "/v1/mobile/projects", body);
export const listEnvironments = (pid: string) => aaGet<Json[]>(`/v1/projects/${pid}/environments`);
export const createEnvironment = (pid: string, body: Json) => aaSend("POST", `/v1/projects/${pid}/environments`, body);
export const updateEnvironment = (eid: string, body: Json) => aaSend("PUT", `/v1/environments/${eid}`, body);
export const deleteEnvironment = (eid: string) => aaSend("DELETE", `/v1/environments/${eid}`);
export const listSecrets = (pid: string) => aaGet<Json[]>("/v1/secrets", { project_id: pid });
export const putSecret = (body: { project_id: string; env_id?: string; name: string; value: string }) => aaSend("PUT", "/v1/secrets", body);
export const deleteSecret = (sid: string) => aaSend("DELETE", `/v1/secrets/${sid}`);
export const listPlans = (pid?: string) => aaGet<Json[]>("/v1/plans", { project_id: pid });
export const createPlan = (pid: string, body: Json) => aaSend("POST", `/v1/projects/${pid}/plans`, body);
export const updatePlan = (id: string, body: Json) => aaSend("PUT", `/v1/plans/${id}`, body);
export const deletePlan = (id: string) => aaSend("DELETE", `/v1/plans/${id}`);
export const runPlan = (id: string) => aaSend("POST", `/v1/plans/${id}/run`);
export const startRun = (pid: string, body: Json) => aaSend("POST", `/v1/projects/${pid}/runs`, body);
export const projectFlaky = (pid: string) => aaGet(`/v1/projects/${pid}/flaky`);

// ---------------------------------------------------------------- runs, findings
export const listRuns = (params: Json = {}) => aaGet<Json>("/v1/exec/runs", { kind: "mobile", page_size: 50, ...params });
export const getRun = (id: string) => aaGet(`/v1/exec/runs/${id}`);
export const cancelRun = (id: string) => aaSend("POST", `/v1/exec/runs/${id}/cancel`);
export const deleteRun = (id: string) => aaSend("DELETE", `/v1/exec/runs/${id}`);
export const evidenceBlob = (rid: string, resultId: string | number, i: number) => aaBlob(`/v1/exec/runs/${rid}/evidence/${resultId}/${i}`);
export const runScreenBlob = (rid: string) => aaBlob(`/v1/exec/runs/${rid}/screen?t=${Date.now()}`);
export const evidenceUrl = (rid: string, resultId: string, i: number) => aaUrl(`/v1/exec/runs/${rid}/evidence/${resultId}/${i}`);
export const runScreenUrl = (rid: string, t: number) => aaUrl(`/v1/exec/runs/${rid}/screen`, { t });
export const junitUrl = (rid: string) => aaUrl(`/v1/exec/runs/${rid}/junit`);
export const listFindings = (params: Json = {}) => aaGet<Json>("/v1/findings", params);
export const updateFinding = (id: string, body: Json) => aaSend("PUT", `/v1/findings/${id}`, body);

// ---------------------------------------------------------------- device sessions
export const listSessions = (params: Json = {}) => aaGet<{ items: Json[] }>("/v1/device-sessions", params);
export const createSession = (body: { device_id: string; app_id: string; project_id?: string }) => aaSend("POST", "/v1/device-sessions", body);
export const getSession = (id: string) => aaGet(`/v1/device-sessions/${id}`);
export const closeSession = (id: string) => aaSend("POST", `/v1/device-sessions/${id}/close`);
export const sessionOp = (id: string, body: Json) => aaSend("POST", `/v1/device-sessions/${id}/ops`, body);
export const getSessionOp = (id: string, oid: string) => aaGet(`/v1/device-sessions/${id}/ops/${oid}`);
export const sessionScreen = (id: string, seq: number) => aaBlob(`/v1/device-sessions/${id}/screen?v=${seq}`);

// ---------------------------------------------------------------- range app, tokens, audit
export const rangeMobile = () => aaGet("/v1/range/mobile");
export const rangeSpecUrl = () => aaUrl("/v1/range/mobile/spec");
export const rangeApkUrl = () => aaUrl("/v1/range/mobile/app.apk");
export const listTokens = () => aaGet<Json[]>("/v1/tokens");
export const createToken = (name: string, days = 0) => aaSend("POST", "/v1/tokens", { name, expires_in_days: days });
export const revokeToken = (id: string) => aaSend("DELETE", `/v1/tokens/${id}`);
export const listAudit = (params: Json = {}) => aaGet<Json>("/v1/audit", params);
