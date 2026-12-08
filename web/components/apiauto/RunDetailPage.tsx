"use client";

/**
 * `/api-automation/runs/[id]` — execution report: summary, failure clusters
 * (rule-based, optional AI root-cause analysis), per-case step evidence
 * (request / response / assertions / cURL), compare with the last pass,
 * defect drafts (push is reserved for phase 3), JUnit download, re-run.
 */
import Link from "next/link";
import { useRouter } from "next/navigation";
import { useCallback, useEffect, useMemo, useState } from "react";
import { Bug, ChevronDown, ChevronRight, Download, GitCompare, RotateCcw, Sparkles, Square, Wrench } from "lucide-react";

import { Button, Dialog, EmptyState, Field, InlineAlert, Select, Skeleton, StatusChip, FORM_INPUT_CLASS, cn } from "@/shared/ui";
import { apiUrl } from "@/shared/api/client";
import {
  analyzeRun,
  compareItem,
  defectFromItem,
  getApiRun,
  getItemSteps,
  getRepairJob,
  junitUrl,
  pushDefect,
  reclusterRun,
  repairGates,
  startRepair,
  updateCase,
  updateDefect,
  type ApiExecItem,
  type ApiRun,
  type CompareResult,
  type Defect,
  type FailureCluster,
  type RepairGate,
  type RepairJob,
  type RepairProposal,
  type StepResult,
} from "@/lib/apiauto-api";
import { cancelExecRun, rerunExecRun } from "@/lib/webauto-ops-api";
import { useWaT, type WaT } from "@/components/webauto/ops/i18n";
import { triggerLabel } from "@/components/webauto/ops/shared";
import {
  ApiShell,
  Card,
  CodeBlock,
  Crumb,
  ExecStatusChip,
  StatCard,
  StepList,
  errMsg,
  errorKindLabel,
  fmtDuration,
  fmtTime,
  usePolling,
  useQueryParam,
} from "./shared";

function clusterTone(cat: string) {
  if (cat === "server" || cat === "assertion") return "danger" as const;
  if (cat === "contract") return "info" as const;
  return "warning" as const;
}

function clusterCategoryLabel(tt: WaT, cat: string) {
  switch (cat) {
    case "env":
      return tt("aa.cl.env", "Environment", "环境问题");
    case "auth":
      return tt("aa.cl.auth", "Auth", "鉴权问题");
    case "data":
      return tt("aa.cl.data", "Test data", "数据问题");
    case "blocked":
      return tt("aa.cl.blocked", "Blocked by policy", "安全策略拦截");
    case "case":
      return tt("aa.cl.case", "Case error", "用例错误");
    case "contract":
      return tt("aa.cl.contract", "Contract drift", "契约不一致");
    case "server":
      return tt("aa.cl.server", "Server error", "服务端错误");
    case "assertion":
      return tt("aa.cl.assertion", "Business assertion", "业务断言");
    case "platform":
      return tt("aa.cl.platform", "Platform", "平台异常");
    case "unconfirmed":
      return tt("aa.cl.unconfirmed", "Pending expectation", "待确认期望");
    default:
      return cat;
  }
}

// ---------------------------------------------------------------------------
// Item row with lazy step evidence
// ---------------------------------------------------------------------------

function ItemRow({ run, item, open, onToggle, onDefect }: { run: ApiRun; item: ApiExecItem; open: boolean; onToggle: () => void; onDefect: (d: Defect) => void }) {
  const { tt } = useWaT();
  const [steps, setSteps] = useState<StepResult[] | null>(null);
  const [cmp, setCmp] = useState<CompareResult | null>(null);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const report = item.report as { type?: string; error_kind?: string; iterations?: number; contract_warnings?: number; attempts?: string[] };

  useEffect(() => {
    if (open && steps == null && item.case_type === "api_case") {
      getItemSteps(item.id)
        .then(setSteps)
        .catch((err) => setError(errMsg(err)));
    }
  }, [open, steps, item.id, item.case_type]);

  const compare = async () => {
    try {
      setCmp(await compareItem(item.id));
    } catch (err) {
      setError(errMsg(err));
    }
  };

  const defect = async () => {
    setBusy(true);
    try {
      onDefect(await defectFromItem(run.id, item.id));
    } catch (err) {
      setError(errMsg(err));
    } finally {
      setBusy(false);
    }
  };

  const failed = item.status === "failed" || item.status === "error";
  return (
    <li id={`item-${item.id}`} className="rounded-lg border border-border">
      <button type="button" onClick={onToggle} className="flex w-full items-center gap-2 px-3 py-2 text-left">
        {open ? <ChevronDown className="h-4 w-4 shrink-0" /> : <ChevronRight className="h-4 w-4 shrink-0" />}
        <ExecStatusChip status={item.flaky ? "flaky" : item.status} />
        <span className="min-w-0 flex-1 truncate text-sm">{item.script_title}</span>
        {item.case_type !== "api_case" && <StatusChip tone="neutral">{tt("aa.rd.web", "Web", "Web")}</StatusChip>}
        {report?.error_kind && failed && <span className="text-xs text-muted-foreground">{errorKindLabel(tt, report.error_kind)}</span>}
        {(report?.contract_warnings ?? 0) > 0 && <span className="text-xs text-amber-600">{tt("aa.rd.contract", "{{n}} contract warnings", "{{n}} 条契约告警", { n: report.contract_warnings })}</span>}
        <span className="text-xs text-muted-foreground">{fmtDuration(item.duration_s)}</span>
      </button>
      {open && (
        <div className="space-y-2 border-t border-border px-3 py-3">
          <div className="flex flex-wrap items-center gap-2">
            {item.case_type === "api_case" ? (
              <Link href={`/api-automation/cases/${item.script_id}`} className="text-xs text-primary hover:underline">
                {tt("aa.rd.openCase", "Open case #{{id}} (v{{v}})", "打开用例 #{{id}}（v{{v}}）", { id: item.script_id, v: item.script_version })}
              </Link>
            ) : (
              <Link href={`/automation/runs/${encodeURIComponent(run.id)}`} className="text-xs text-primary hover:underline">
                {tt("aa.rd.openWeb", "Open in web automation", "在 Web 自动化中查看")}
              </Link>
            )}
            {failed && item.case_type === "api_case" && (
              <>
                <Button size="sm" variant="ghost" onClick={compare}>
                  <GitCompare className="mr-1 h-3.5 w-3.5" />
                  {tt("aa.rd.compare", "Compare with last pass", "与上次通过对比")}
                </Button>
                <Button size="sm" variant="ghost" onClick={defect} disabled={busy}>
                  <Bug className="mr-1 h-3.5 w-3.5" />
                  {tt("aa.rd.defect", "Create defect draft", "生成缺陷草稿")}
                </Button>
              </>
            )}
            {(report?.attempts?.length ?? 0) > 1 && (
              <span className="text-xs text-muted-foreground">
                {tt("aa.rd.attempts", "Attempts: {{a}}", "尝试：{{a}}", { a: (report.attempts ?? []).join(" → ") })}
              </span>
            )}
          </div>
          {item.error && <div className="rounded-md bg-destructive/10 px-2 py-1 text-xs text-destructive">{item.error}</div>}
          {error && <InlineAlert tone="danger">{error}</InlineAlert>}
          {cmp && (
            <div className="rounded-lg border border-border p-2 text-xs">
              {!cmp.available ? (
                tt("aa.rd.noPass", "This case has never passed before.", "该用例此前从未通过。")
              ) : (
                <div className="space-y-1">
                  <div>
                    {tt("aa.rd.lastPass", "Last pass: {{run}} (case v{{a}}, now v{{b}})", "上次通过：{{run}}（用例 v{{a}}，当前 v{{b}}）", {
                      run: cmp.last_pass_run_id,
                      a: cmp.last_pass_version,
                      b: cmp.current_version,
                    })}
                  </div>
                  {(cmp.changes ?? []).length === 0 ? (
                    <div className="text-muted-foreground">{tt("aa.rd.noDiff", "No difference in status / response structure.", "状态码 / 响应结构无差异。")}</div>
                  ) : (
                    (cmp.changes ?? []).map((ch, i) => (
                      <div key={i}>
                        <span className="font-medium">{ch.step}</span>
                        <ul className="ml-4 list-disc">
                          {ch.diff.map((d, j) => (
                            <li key={j} className="font-mono">
                              {d}
                            </li>
                          ))}
                        </ul>
                      </div>
                    ))
                  )}
                </div>
              )}
            </div>
          )}
          {item.case_type === "api_case" ? (
            steps == null ? (
              <Skeleton className="h-20" />
            ) : (
              <StepList steps={steps} />
            )
          ) : (
            item.log_tail && <pre className="max-h-48 overflow-auto rounded bg-muted p-2 text-[11px]">{item.log_tail}</pre>
          )}
        </div>
      )}
    </li>
  );
}

// ---------------------------------------------------------------------------
// Clusters
// ---------------------------------------------------------------------------

function ClusterCard({ c, active, onPick, gates }: { c: FailureCluster; active: boolean; onPick: () => void; gates: Record<string, RepairGate> | null }) {
  const { tt } = useWaT();
  const g = c.item_ids.map((id) => gates?.[String(id)]).filter((x): x is RepairGate => !!x);
  const fixable = g.filter((x) => x.repairable).length;
  const refused = g.find((x) => !x.repairable);
  return (
    <button
      type="button"
      onClick={onPick}
      className={cn("w-full rounded-lg border px-3 py-2 text-left transition-colors", active ? "border-primary bg-primary/5" : "border-border hover:border-primary/40")}
    >
      <div className="flex flex-wrap items-center gap-2">
        <StatusChip tone={clusterTone(c.category)}>{clusterCategoryLabel(tt, c.category)}</StatusChip>
        {c.detail.api && <span className="font-mono text-xs">{c.detail.api}</span>}
        <span className="ml-auto text-xs font-medium tabular-nums">{tt("aa.rd.nCases", "{{n}} cases", "{{n}} 个用例", { n: c.item_ids.length })}</span>
      </div>
      {c.detail.reason && <div className="mt-1 truncate font-mono text-[11px] text-muted-foreground">{c.detail.reason}</div>}
      {g.length > 0 && (
        <div className={cn("mt-1 flex items-center gap-1 text-[11px]", fixable ? "text-primary" : "text-muted-foreground")}>
          <Wrench className="h-3 w-3 shrink-0" />
          {fixable
            ? tt("aa.rp.fixable", "{{n}} can be repaired by AI", "{{n}} 个可 AI 修复", { n: fixable })
            : tt("aa.rp.notFixable", "Not for AI repair: {{why}}", "不建议 AI 修复：{{why}}", { why: refused?.advice || refused?.reason || "" })}
        </div>
      )}
      {c.ai_summary ? (
        <div className="mt-1 flex items-start gap-1 text-xs">
          <Sparkles className="mt-0.5 h-3 w-3 shrink-0 text-primary" />
          <span>{c.ai_summary}</span>
        </div>
      ) : (
        c.suspected_cause && <div className="mt-1 text-xs text-muted-foreground">{c.suspected_cause}</div>
      )}
    </button>
  );
}

// ---------------------------------------------------------------------------
// AI repair (P0-B)
// ---------------------------------------------------------------------------

function proposalTone(status: string) {
  if (status === "verified") return "success" as const;
  if (status === "refused" || status === "declined") return "neutral" as const;
  return "warning" as const;
}

function proposalLabel(tt: WaT, status: string) {
  switch (status) {
    case "verified":
      return tt("aa.rp.verified", "Fixed · re-run passed", "已修复 · 复验通过");
    case "failed":
      return tt("aa.rp.failed", "Re-run still failing", "复验仍失败");
    case "refused":
      return tt("aa.rp.refused", "Not repaired", "不修复");
    case "declined":
      return tt("aa.rp.declined", "AI: not a case problem", "AI 判断非用例问题");
    default:
      return tt("aa.rp.skipped", "Skipped", "已跳过");
  }
}

function ProposalCard({ runId, p, onDefect }: { runId: string; p: RepairProposal; onDefect: (d: Defect) => void }) {
  const { tt } = useWaT();
  const [state, setState] = useState<"" | "saving" | "saved">("");
  const [showDiff, setShowDiff] = useState(p.status === "verified");
  const [error, setError] = useState("");
  const save = async () => {
    if (!p.content) return;
    setState("saving");
    setError("");
    try {
      await updateCase(p.case_id, { content: p.content, change_note: `AI 修复（${runId}）${p.note ? "：" + p.note : ""}`.slice(0, 300) });
      setState("saved");
    } catch (err) {
      setError(errMsg(err));
      setState("");
    }
  };
  const defect = async () => {
    try {
      onDefect(await defectFromItem(runId, p.item_id));
    } catch (err) {
      setError(errMsg(err));
    }
  };
  return (
    <li className="space-y-2 rounded-lg border border-border p-3">
      <div className="flex flex-wrap items-center gap-2">
        <StatusChip tone={proposalTone(p.status)}>{proposalLabel(tt, p.status)}</StatusChip>
        <Link href={`/api-automation/cases/${p.case_id}`} className="min-w-0 flex-1 truncate text-sm font-medium hover:underline">
          {p.case_name}
        </Link>
        {p.stale && <span className="text-[11px] text-amber-600">{tt("aa.rp.stale", "case edited since this run", "执行后用例已被修改")}</span>}
      </div>
      {p.gate && <div className="text-xs text-muted-foreground">{p.gate.reason}</div>}
      {p.status === "refused" && p.gate?.advice && <div className="text-xs">{p.gate.advice}</div>}
      {p.note && (
        <div className="flex items-start gap-1 text-xs">
          <Sparkles className="mt-0.5 h-3 w-3 shrink-0 text-primary" />
          <span>{p.note}</span>
        </div>
      )}
      {p.status === "failed" && p.verification?.error && (
        <div className="font-mono text-[11px] text-destructive">{p.verification.error}</div>
      )}
      {p.diff && (
        <div>
          <button type="button" onClick={() => setShowDiff((v) => !v)} className="flex items-center gap-1 text-xs text-muted-foreground hover:text-foreground">
            {showDiff ? <ChevronDown className="h-3 w-3" /> : <ChevronRight className="h-3 w-3" />}
            {tt("aa.rp.diff", "Changes", "改动")}
          </button>
          {showDiff && <CodeBlock value={p.diff} maxHeight={260} className="mt-1" />}
        </div>
      )}
      {error && <InlineAlert tone="danger">{error}</InlineAlert>}
      <div className="flex flex-wrap gap-2">
        {p.status === "verified" && p.content && (
          <Button size="sm" onClick={save} disabled={state !== ""}>
            {state === "saved"
              ? tt("aa.rp.saved", "Saved as a new version", "已保存为新版本")
              : state === "saving"
                ? tt("aa.saving", "Saving…", "保存中…")
                : tt("aa.rp.save", "Save as new version", "保存为新版本")}
          </Button>
        )}
        {(p.gate?.kind === "defect" || p.status === "declined") && (
          <Button size="sm" variant="secondary" onClick={defect}>
            <Bug className="mr-1.5 h-4 w-4" />
            {tt("aa.rp.defect", "Create defect draft", "生成缺陷草稿")}
          </Button>
        )}
      </div>
    </li>
  );
}

function RepairDialog({
  runId,
  jobId,
  onClose,
  onRerun,
  onDefect,
}: {
  runId: string;
  jobId: string;
  onClose: () => void;
  onRerun: () => void;
  onDefect: (d: Defect) => void;
}) {
  const { tt } = useWaT();
  const [job, setJob] = useState<RepairJob | null>(null);
  const [error, setError] = useState("");
  const running = !job || job.status === "queued" || job.status === "running";
  const poll = useCallback(async () => {
    try {
      setJob(await getRepairJob(jobId));
    } catch (err) {
      setError(errMsg(err));
    }
  }, [jobId]);
  useEffect(() => {
    // eslint-disable-next-line react-hooks/set-state-in-effect -- initial fetch
    poll();
  }, [poll]);
  usePolling(poll, 1500, running);
  const st = job?.stats ?? {};
  const proposals = st.proposals ?? [];
  const lastLog = job?.log?.[job.log.length - 1]?.msg;
  return (
    <Dialog
      open
      onClose={onClose}
      size="xl"
      title={tt("aa.rp.title", "AI repair", "AI 修复")}
      description={tt(
        "aa.rp.desc",
        "Only how a case calls the API is changed — never its assertions. Server errors, environment / auth problems and accepted invalid requests are not repaired. Nothing is saved until you confirm.",
        "只修正用例的调用方式，绝不修改断言；服务端错误、环境/鉴权问题、非法请求被接受等情况不做修复。确认之前不会保存任何改动。",
      )}
      footer={
        <>
          <span className="mr-auto text-xs text-muted-foreground">
            {tt("aa.rp.tokens", "{{n}} tokens", "消耗 {{n}} tokens", { n: job?.tokens_used ?? 0 })}
          </span>
          <Button variant="secondary" onClick={onRerun} disabled={running}>
            <RotateCcw className="mr-1.5 h-4 w-4" />
            {tt("aa.rp.rerun", "Re-run failed", "重跑失败用例")}
          </Button>
          <Button variant="ghost" onClick={onClose}>
            {tt("aa.close", "Close", "关闭")}
          </Button>
        </>
      }
    >
      <div className="space-y-3">
        {error && <InlineAlert tone="danger">{error}</InlineAlert>}
        {job?.status === "error" && <InlineAlert tone="danger">{job.error}</InlineAlert>}
        <div className="flex flex-wrap items-center gap-3 text-sm">
          <span>
            {tt("aa.rp.progress", "{{done}} / {{total}} processed", "已处理 {{done}} / {{total}}", { done: st.done ?? 0, total: st.total ?? "…" })}
          </span>
          <StatusChip tone="success">{tt("aa.rp.nVerified", "{{n}} fixed", "修复 {{n}}", { n: st.verified ?? 0 })}</StatusChip>
          {(st.failed ?? 0) > 0 && <StatusChip tone="warning">{tt("aa.rp.nFailed", "{{n}} not fixed", "未修复 {{n}}", { n: st.failed ?? 0 })}</StatusChip>}
          {(st.refused ?? 0) > 0 && <StatusChip tone="neutral">{tt("aa.rp.nRefused", "{{n}} refused", "不修复 {{n}}", { n: st.refused ?? 0 })}</StatusChip>}
          {(st.skipped_over_limit ?? 0) > 0 && (
            <span className="text-xs text-muted-foreground">
              {tt("aa.rp.overLimit", "{{n}} more not processed (limit per run)", "另有 {{n}} 个超出单次上限未处理", { n: st.skipped_over_limit ?? 0 })}
            </span>
          )}
        </div>
        {running && <div className="text-xs text-muted-foreground">{lastLog || tt("aa.rp.queued", "Waiting…", "排队中…")}</div>}
        {proposals.length === 0 && running ? (
          <Skeleton className="h-24" />
        ) : (
          <ul className="space-y-2">
            {proposals.map((p) => (
              <ProposalCard key={p.item_id} runId={runId} p={p} onDefect={onDefect} />
            ))}
          </ul>
        )}
      </div>
    </Dialog>
  );
}

// ---------------------------------------------------------------------------
// Defects
// ---------------------------------------------------------------------------

function DefectDialog({ defect, onClose, onSaved }: { defect: Defect | null; onClose: () => void; onSaved: () => void }) {
  const { tt } = useWaT();
  const [title, setTitle] = useState("");
  const [body, setBody] = useState("");
  const [severity, setSeverity] = useState("normal");
  const [status, setStatus] = useState("draft");
  const [msg, setMsg] = useState<{ tone: "info" | "danger"; text: string } | null>(null);

  useEffect(() => {
    if (!defect) return;
    // eslint-disable-next-line react-hooks/set-state-in-effect -- reset the form when another defect opens
    setTitle(defect.title);
    setBody(defect.body_md);
    setSeverity(defect.severity || "normal");
    setStatus(defect.status || "draft");
    setMsg(null);
  }, [defect]);

  const save = async () => {
    if (!defect) return;
    try {
      await updateDefect(defect.id, { title, body_md: body, severity, status });
      onSaved();
      onClose();
    } catch (err) {
      setMsg({ tone: "danger", text: errMsg(err) });
    }
  };

  const push = async () => {
    if (!defect) return;
    try {
      const r = await pushDefect(defect.id);
      setMsg({
        tone: "info",
        text: r.ok
          ? tt("aa.def.pushed", "Pushed", "已推送")
          : tt("aa.df.pushReserved", "Pushing to ZenTao / Jira / TAPD is reserved for a later phase. Copy the Markdown for now.", "推送到禅道 / Jira / TAPD 为预留接口，将在后续阶段实现，目前请复制 Markdown 手动提交。"),
      });
    } catch (err) {
      setMsg({ tone: "danger", text: errMsg(err) });
    }
  };

  return (
    <Dialog
      open={!!defect}
      onClose={onClose}
      size="lg"
      title={tt("aa.df.title", "Defect draft", "缺陷草稿")}
      footer={
        <>
          <Button variant="ghost" onClick={push}>
            {tt("aa.df.push", "Push to tracker", "推送到缺陷系统")}
          </Button>
          <Button variant="secondary" onClick={onClose}>
            {tt("aa.cancel", "Cancel", "取消")}
          </Button>
          <Button onClick={save}>{tt("aa.save", "Save", "保存")}</Button>
        </>
      }
    >
      <div className="space-y-3">
        <Field label={tt("aa.df.titleLabel", "Title", "标题")}>
          <input className={FORM_INPUT_CLASS} value={title} onChange={(e) => setTitle(e.target.value)} />
        </Field>
        <div className="grid grid-cols-2 gap-3">
          <Field label={tt("aa.df.severity", "Severity", "严重程度")}>
            <Select
              value={severity}
              onChange={setSeverity}
              aria-label={tt("aa.df.severity", "Severity", "严重程度")}
              options={[
                { value: "critical", label: tt("aa.df.critical", "Critical", "致命") },
                { value: "major", label: tt("aa.df.major", "Major", "严重") },
                { value: "normal", label: tt("aa.df.normal", "Normal", "一般") },
                { value: "minor", label: tt("aa.df.minor", "Minor", "轻微") },
              ]}
            />
          </Field>
          <Field label={tt("aa.df.status", "Status", "状态")}>
            <Select
              value={status}
              onChange={setStatus}
              aria-label={tt("aa.df.status", "Status", "状态")}
              options={[
                { value: "draft", label: tt("aa.df.draft", "Draft", "草稿") },
                { value: "confirmed", label: tt("aa.df.confirmed", "Confirmed", "已确认") },
                { value: "rejected", label: tt("aa.df.rejected", "Not a defect", "非缺陷") },
              ]}
            />
          </Field>
        </div>
        <Field label={tt("aa.df.body", "Description (Markdown)", "描述（Markdown）")}>
          <textarea className={cn(FORM_INPUT_CLASS, "h-64 font-mono text-xs")} value={body} onChange={(e) => setBody(e.target.value)} />
        </Field>
        {msg && <InlineAlert tone={msg.tone}>{msg.text}</InlineAlert>}
      </div>
    </Dialog>
  );
}

// ---------------------------------------------------------------------------
// Page
// ---------------------------------------------------------------------------

export default function RunDetailPage({ runId }: { runId: string }) {
  const { tt, lang } = useWaT();
  const router = useRouter();
  const [run, setRun] = useState<ApiRun | null>(null);
  const [error, setError] = useState("");
  const [itemParam, setItemParam] = useQueryParam("item", "");
  const [openItems, setOpenItems] = useState<Set<number>>(new Set());
  const [cluster, setCluster] = useState<number | null>(null);
  const [filter, setFilter] = useState<"all" | "failed">("all");
  const [analyzing, setAnalyzing] = useState(false);
  const [editDefect, setEditDefect] = useState<Defect | null>(null);
  const [busy, setBusy] = useState(false);
  const [gates, setGates] = useState<Record<string, RepairGate> | null>(null);
  const [repairJobId, setRepairJobId] = useState<string | null>(null);

  const load = useCallback(async () => {
    try {
      setRun(await getApiRun(runId));
      setError("");
    } catch (err) {
      setError(errMsg(err));
    }
  }, [runId]);
  useEffect(() => {
    load();
  }, [load]);
  const active = !!run && (run.active || run.status === "running" || run.status === "queued");
  usePolling(load, 2000, active);
  const failedTotal = (run?.items ?? []).filter((i) => i.status === "failed" || i.status === "error").length;
  useEffect(() => {
    if (!run || active || failedTotal === 0) return;
    let stop = false;
    repairGates(runId)
      .then((g) => {
        if (!stop) setGates(g);
      })
      .catch(() => undefined);
    return () => {
      stop = true;
    };
  }, [runId, run?.status, active, failedTotal]); // eslint-disable-line react-hooks/exhaustive-deps
  const repairableIds = useMemo(() => {
    const scope = cluster != null ? new Set(run?.clusters?.find((x) => x.id === cluster)?.item_ids ?? []) : null;
    return Object.entries(gates ?? {})
      .filter(([id, g]) => g.repairable && (!scope || scope.has(Number(id))))
      .map(([id]) => Number(id));
  }, [gates, cluster, run]);
  const repair = async () => {
    setBusy(true);
    try {
      const { job_id } = await startRepair(runId, cluster != null ? { cluster_id: cluster } : {});
      setRepairJobId(job_id);
    } catch (err) {
      setError(errMsg(err));
    } finally {
      setBusy(false);
    }
  };

  useEffect(() => {
    if (!itemParam) return;
    const id = Number(itemParam);
    setOpenItems((s) => new Set([...s, id]));
    setTimeout(() => document.getElementById(`item-${id}`)?.scrollIntoView({ block: "center" }), 300);
  }, [itemParam]);

  const items = useMemo(() => {
    let list = (run?.items ?? []) as ApiExecItem[];
    if (cluster != null) {
      const c = run?.clusters?.find((x) => x.id === cluster);
      const ids = new Set(c?.item_ids ?? []);
      list = list.filter((i) => ids.has(i.id));
    } else if (filter === "failed") list = list.filter((i) => i.status === "failed" || i.status === "error" || i.flaky);
    return list;
  }, [run, cluster, filter]);

  const analyse = async () => {
    setAnalyzing(true);
    try {
      if (!run?.clusters?.length) await reclusterRun(runId);
      await analyzeRun(runId);
      await load();
    } catch (err) {
      setError(errMsg(err));
    } finally {
      setAnalyzing(false);
    }
  };

  const rerun = async (failedOnly: boolean) => {
    setBusy(true);
    try {
      const { run_id } = await rerunExecRun(runId, failedOnly);
      router.push(`/api-automation/runs/${encodeURIComponent(run_id)}`);
    } catch (err) {
      setError(errMsg(err));
    } finally {
      setBusy(false);
    }
  };

  if (!run) {
    return (
      <ApiShell title={runId} breadcrumb={<Crumb href="/api-automation/runs">{tt("aa.nav.runs", "Executions", "执行记录")}</Crumb>}>
        {error ? <InlineAlert tone="danger">{error}</InlineAlert> : <Skeleton className="h-96" />}
      </ApiShell>
    );
  }

  const st = run.stats;
  const failedCount = (st.failed ?? 0) + (st.error ?? 0);
  const dur = run.finished_at && run.started_at ? run.finished_at - run.started_at : null;
  const passRate = st.total ? Math.round(((st.passed ?? 0) / st.total) * 100) : null;

  return (
    <ApiShell
      title={run.title}
      breadcrumb={
        <>
          <Crumb href="/api-automation/runs">{tt("aa.nav.runs", "Executions", "执行记录")}</Crumb>
          <Crumb>{run.id}</Crumb>
        </>
      }
      subtitle={
        <span className="flex flex-wrap items-center gap-2">
          <ExecStatusChip status={run.status} />
          <span>{run.env?.name ?? tt("aa.env.none", "No environment", "不指定环境")}</span>
          <span>·</span>
          <span>
            {triggerLabel(tt, run.trigger)} · {run.triggered_by}
          </span>
          <span>·</span>
          <span>{fmtTime(run.created_at, lang)}</span>
        </span>
      }
      actions={
        <>
          {active ? (
            <Button size="sm" variant="secondary" onClick={() => cancelExecRun(run.id).then(load)}>
              <Square className="mr-1.5 h-3.5 w-3.5" />
              {tt("aa.gen.cancel", "Cancel", "取消")}
            </Button>
          ) : (
            <>
              {failedCount > 0 && (
                <Button size="sm" variant="secondary" onClick={() => rerun(true)} disabled={busy}>
                  <RotateCcw className="mr-1.5 h-4 w-4" />
                  {tt("aa.rd.rerunFailed", "Re-run failed", "重跑失败")}
                </Button>
              )}
              <Button size="sm" variant="ghost" onClick={() => rerun(false)} disabled={busy}>
                {tt("aa.rd.rerun", "Re-run all", "全部重跑")}
              </Button>
            </>
          )}
          <a href={apiUrl(junitUrl(run.id))} download>
            <Button size="sm" variant="ghost">
              <Download className="mr-1.5 h-4 w-4" />
              {tt("aa.rd.junit", "JUnit", "JUnit")}
            </Button>
          </a>
        </>
      }
    >
      <div className="space-y-4">
        {error && <InlineAlert tone="danger">{error}</InlineAlert>}
        {run.error && <InlineAlert tone="danger">{run.error}</InlineAlert>}
        <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-5">
          <StatCard label={tt("aa.rd.total", "Cases", "用例")} value={st.total ?? 0} />
          <StatCard label={tt("aa.res.passed", "Passed", "通过")} value={st.passed ?? 0} tone="success" hint={passRate != null ? `${passRate}%` : undefined} />
          <StatCard label={tt("aa.res.failed", "Failed", "失败")} value={failedCount} tone={failedCount ? "danger" : undefined} />
          <StatCard label={tt("aa.rd.flaky", "Flaky", "不稳定")} value={st.flaky ?? 0} tone={st.flaky ? "warning" : undefined} />
          <StatCard label={tt("aa.rd.duration", "Duration", "耗时")} value={dur != null ? fmtDuration(dur) : active ? "…" : "—"} />
        </div>

        {(run.clusters?.length ?? 0) > 0 || (!active && failedCount > 0) ? (
          <Card className="space-y-3">
            <div className="flex flex-wrap items-center gap-2">
              <h2 className="text-sm font-semibold">{tt("aa.rd.clusters", "Failure clusters", "失败聚类")}</h2>
              <span className="text-xs text-muted-foreground">
                {tt("aa.rd.clustersHint", "Same root cause → one group. Fix the biggest group first.", "同一根因归为一组，优先处理用例数最多的组。")}
              </span>
              <Button
                size="sm"
                variant="secondary"
                className="ml-auto"
                onClick={repair}
                disabled={busy || active || repairableIds.length === 0}
                title={tt(
                  "aa.rp.btnHint",
                  "Fix how the case calls the API (parameters, body, extraction); assertions are never changed. Each fix is re-run before you review it.",
                  "修正用例的调用方式（参数、请求体、取值），绝不修改断言；每个修复都会先复验，再由你确认保存。",
                )}
              >
                <Wrench className="mr-1.5 h-4 w-4" />
                {cluster != null ? tt("aa.rp.btnCluster", "AI repair this group", "AI 修复本组") : tt("aa.rp.btn", "AI repair", "AI 修复")}
                {repairableIds.length > 0 && <span className="ml-1 tabular-nums">({repairableIds.length})</span>}
              </Button>
              <Button size="sm" variant="secondary" onClick={analyse} disabled={analyzing || active}>
                <Sparkles className="mr-1.5 h-4 w-4" />
                {analyzing ? tt("aa.rd.analyzing", "Analysing…", "分析中…") : tt("aa.rd.analyze", "AI root-cause analysis", "AI 根因分析")}
              </Button>
            </div>
            {(run.clusters ?? []).length === 0 ? (
              <div className="text-sm text-muted-foreground">{tt("aa.rd.noClusters", "Not clustered yet — run the analysis.", "尚未聚类 —— 可点击分析。")}</div>
            ) : (
              <div className="grid gap-2 md:grid-cols-2">
                {(run.clusters ?? []).map((c) => (
                  <ClusterCard key={c.id} c={c} gates={gates} active={cluster === c.id} onPick={() => setCluster(cluster === c.id ? null : c.id)} />
                ))}
              </div>
            )}
          </Card>
        ) : null}

        <Card className="space-y-3">
          <div className="flex flex-wrap items-center gap-2">
            <h2 className="text-sm font-semibold">{tt("aa.rd.items", "Cases", "用例明细")}</h2>
            {cluster != null ? (
              <button type="button" onClick={() => setCluster(null)} className="rounded-full bg-primary/10 px-2 py-0.5 text-xs">
                {tt("aa.rd.clusterFilter", "Filtered by cluster ×", "按聚类筛选 ×")}
              </button>
            ) : (
              <div className="flex gap-1 text-xs">
                {(["all", "failed"] as const).map((f) => (
                  <button
                    key={f}
                    type="button"
                    onClick={() => setFilter(f)}
                    className={cn("rounded-full px-2 py-0.5", filter === f ? "bg-muted font-medium" : "text-muted-foreground")}
                  >
                    {f === "all" ? tt("aa.rd.all", "All", "全部") : tt("aa.rd.onlyFailed", "Failed & flaky", "失败与不稳定")}
                  </button>
                ))}
              </div>
            )}
            <span className="ml-auto text-xs text-muted-foreground">{items.length}</span>
          </div>
          {items.length === 0 ? (
            <EmptyState compact title={active ? tt("aa.rd.waiting", "Waiting for results…", "等待执行结果…") : tt("aa.rd.noItems", "Nothing to show", "无内容")} />
          ) : (
            <ul className="space-y-1.5">
              {items.map((it) => (
                <ItemRow
                  key={it.id}
                  run={run}
                  item={it}
                  open={openItems.has(it.id)}
                  onToggle={() => {
                    setOpenItems((s) => {
                      const n = new Set(s);
                      if (n.has(it.id)) n.delete(it.id);
                      else n.add(it.id);
                      return n;
                    });
                    if (String(it.id) === itemParam) setItemParam("");
                  }}
                  onDefect={(d) => {
                    load();
                    setEditDefect(d);
                  }}
                />
              ))}
            </ul>
          )}
        </Card>

        {(run.defects?.length ?? 0) > 0 && (
          <Card className="space-y-2">
            <h2 className="text-sm font-semibold">{tt("aa.rd.defects", "Defect drafts", "缺陷草稿")}</h2>
            <ul className="divide-y divide-border">
              {(run.defects ?? []).map((d) => (
                <li key={d.id} className="flex items-center gap-2 py-1.5 text-sm">
                  <StatusChip tone={d.status === "confirmed" ? "danger" : d.status === "rejected" ? "neutral" : "warning"}>{d.status}</StatusChip>
                  <button type="button" onClick={() => setEditDefect(d)} className="min-w-0 flex-1 truncate text-left hover:underline">
                    {d.title}
                  </button>
                  <span className="text-xs text-muted-foreground">{d.severity}</span>
                  <span className="text-xs text-muted-foreground">{fmtTime(d.created_at, lang)}</span>
                </li>
              ))}
            </ul>
          </Card>
        )}
      </div>
      <DefectDialog defect={editDefect} onClose={() => setEditDefect(null)} onSaved={load} />
      {repairJobId && (
        <RepairDialog
          runId={runId}
          jobId={repairJobId}
          onClose={() => setRepairJobId(null)}
          onRerun={() => rerun(true)}
          onDefect={(d) => {
            load();
            setEditDefect(d);
          }}
        />
      )}
    </ApiShell>
  );
}
