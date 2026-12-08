"use client";

/**
 * P2-C — where expectations come from, 待确认 review and AI strengthening.
 *
 *   SourceChip           expectation source badge (doc / rule / request / observed …)
 *   ExpectationsPanel    case side panel: every main-step check with its source;
 *                        pending ones can be confirmed or removed (audited, new version)
 *   StrengthenLauncher   pick an environment → AI strengthening job → proposals
 *                        (add-only, verified, nothing saved until confirmed)
 */
import Link from "next/link";
import { useCallback, useEffect, useState } from "react";
import { AlertTriangle, Check, ChevronDown, ChevronRight, ShieldPlus, Sparkles, X } from "lucide-react";

import { Button, Dialog, EmptyState, InlineAlert, Skeleton, StatusChip } from "@/shared/ui";
import {
  decideExpectations,
  getStrengthenJob,
  startStrengthen,
  updateCase,
  type ApiCaseDetail,
  type CaseExpectation,
  type StrengthenJob,
  type StrengthenProposal,
} from "@/lib/apiauto-api";
import { useWaT, type WaT } from "@/components/webauto/ops/i18n";
import { CodeBlock, EnvSelect, StrengthChip, errMsg, strengthLabel, usePolling } from "./shared";

// ---------------------------------------------------------------------------
// Sources
// ---------------------------------------------------------------------------

export function sourceOfExpectationLabel(tt: WaT, source: string): string {
  switch (source) {
    case "doc":
      return tt("aa.src.doc", "API doc", "接口文档");
    case "requirement":
      return tt("aa.src.requirement", "Business rule", "业务规则");
    case "request":
      return tt("aa.src.request", "Request echo", "请求回显");
    case "convention":
      return tt("aa.src.convention", "Convention", "通用约定");
    case "example":
      return tt("aa.src.example", "Doc example", "文档示例");
    case "observed":
      return tt("aa.src.observed", "Observed", "响应观测");
    case "reviewed":
      return tt("aa.src.reviewed", "Confirmed", "人工确认");
    default:
      return tt("aa.src.manual", "Manual", "手写");
  }
}

export function SourceChip({ source, refText, pending }: { source: string; refText?: string; pending?: boolean }) {
  const { tt } = useWaT();
  // amber only when the value still needs a person; structural / cross-step checks tagged "observed" are fine
  const tone = pending ? "warning" : source && source !== "observed" && source !== "example" ? "info" : "neutral";
  return (
    <span className="inline-flex items-center gap-1">
      <StatusChip tone={tone} title={refText || undefined}>
        {sourceOfExpectationLabel(tt, source)}
        {refText && source === "requirement" ? ` ${refText}` : ""}
      </StatusChip>
      {pending && <StatusChip tone="danger">{tt("aa.src.pending", "Pending review", "待确认")}</StatusChip>}
    </span>
  );
}

function checkText(check: Record<string, unknown>): string {
  const target = (check.jsonpath ?? check.jmespath ?? check.header ?? check.expr ?? (check.status !== undefined ? "status" : "")) as string;
  const rest = Object.entries(check)
    .filter(([k]) => !["jsonpath", "jmespath", "header", "expr"].includes(k))
    .map(([k, v]) => `${k} ${typeof v === "string" ? v : JSON.stringify(v)}`)
    .join(" · ");
  return [target, rest].filter(Boolean).join("  ");
}

// ---------------------------------------------------------------------------
// Case side panel
// ---------------------------------------------------------------------------

export function ExpectationsPanel({ c, onChanged, onStrengthen }: { c: ApiCaseDetail; onChanged: (n: ApiCaseDetail) => void; onStrengthen: () => void }) {
  const { tt } = useWaT();
  const [busy, setBusy] = useState("");
  const [error, setError] = useState("");
  const items: CaseExpectation[] = c.expectations ?? [];
  const pending = items.filter((e) => e.pending);
  const decide = async (action: "confirm" | "reject", keys?: string[]) => {
    setBusy(`${action}:${keys?.join(",") ?? "all"}`);
    setError("");
    try {
      onChanged(await decideExpectations(c.id, { action, keys }));
    } catch (err) {
      setError(errMsg(err));
    } finally {
      setBusy("");
    }
  };
  return (
    <div className="space-y-3 text-sm">
      <div className="flex flex-wrap items-center gap-2">
        {c.strength && <StrengthChip s={c.strength} />}
        <span className="text-xs text-muted-foreground">{c.strength?.reasons.join(" · ")}</span>
      </div>
      <p className="text-xs text-muted-foreground">
        {tt(
          "aa.src.hint",
          "Every expected value should be traceable: API doc, business rule, the request itself or a generic convention. Values the AI copied from a response are 'pending' — they do not count toward strength and their failures are not reported as defects until a person confirms them.",
          "每个期望值都应有依据：接口文档、业务规则、请求本身或通用约定。AI 从响应中抄来的值标记为「待确认」——确认之前不计入断言强度，失败也不会判为缺陷。",
        )}
      </p>
      {c.kind === "dsl" && (
        <Button size="sm" variant="secondary" onClick={onStrengthen}>
          <ShieldPlus className="mr-1.5 h-4 w-4" />
          {tt("aa.sx.btn", "AI strengthen assertions", "AI 增强断言")}
        </Button>
      )}
      {error && <InlineAlert tone="danger">{error}</InlineAlert>}
      {pending.length > 0 && (
        <InlineAlert tone="warning" title={tt("aa.src.pendingTitle", "{{n}} expectations pending review", "{{n}} 条期望待确认", { n: pending.length })}>
          <div className="mt-1 flex flex-wrap gap-2">
            <Button size="sm" onClick={() => decide("confirm")} disabled={!!busy}>
              <Check className="mr-1 h-3.5 w-3.5" />
              {tt("aa.src.confirmAll", "Confirm all", "全部确认")}
            </Button>
            <Button size="sm" variant="ghost" onClick={() => decide("reject")} disabled={!!busy}>
              <X className="mr-1 h-3.5 w-3.5" />
              {tt("aa.src.rejectAll", "Remove all", "全部删除")}
            </Button>
          </div>
        </InlineAlert>
      )}
      {items.length === 0 ? (
        <EmptyState title={tt("aa.src.empty", "No assertions in the main steps", "主步骤没有断言")} />
      ) : (
        <ul className="space-y-1.5">
          {items.map((e) => (
            <li key={e.key} className="rounded-md border border-border px-2 py-1.5">
              <div className="flex flex-wrap items-center gap-2">
                <span className="text-[11px] text-muted-foreground">{e.step}</span>
                <span className="ml-auto">
                  <SourceChip source={e.source} refText={e.ref} pending={e.pending} />
                </span>
              </div>
              <div className="mt-0.5 break-all font-mono text-[11px]">{checkText(e.check)}</div>
              {e.source === "reviewed" && e.ref && <div className="text-[11px] text-muted-foreground">{e.ref}</div>}
              {e.pending && (
                <div className="mt-1 flex gap-2">
                  <Button size="sm" variant="secondary" onClick={() => decide("confirm", [e.key])} disabled={!!busy}>
                    {tt("aa.src.confirm", "Confirm", "确认")}
                  </Button>
                  <Button size="sm" variant="ghost" onClick={() => decide("reject", [e.key])} disabled={!!busy}>
                    {tt("aa.src.reject", "Remove", "删除")}
                  </Button>
                </div>
              )}
            </li>
          ))}
        </ul>
      )}
    </div>
  );
}

// ---------------------------------------------------------------------------
// AI strengthening
// ---------------------------------------------------------------------------

function proposalTone(status: string) {
  if (status === "verified") return "success" as const;
  if (status === "failed") return "warning" as const;
  return "neutral" as const;
}

function proposalLabel(tt: WaT, status: string) {
  switch (status) {
    case "verified":
      return tt("aa.sx.verified", "Strengthened · re-run passed", "已增强 · 复验通过");
    case "unchanged":
      return tt("aa.sx.unchanged", "Nothing to add", "无可新增");
    case "failed":
      return tt("aa.sx.failed", "Not verified", "复验未通过");
    default:
      return tt("aa.sx.skipped", "Skipped", "已跳过");
  }
}

function ProposalCard({ p, jobId, onSaved }: { p: StrengthenProposal; jobId: string; onSaved?: (caseId: number) => void }) {
  const { tt } = useWaT();
  const [state, setState] = useState<"" | "saving" | "saved">("");
  const [showDiff, setShowDiff] = useState(p.status === "verified");
  const [error, setError] = useState("");
  const save = async () => {
    if (!p.content) return;
    setState("saving");
    setError("");
    try {
      await updateCase(p.case_id, {
        content: p.content,
        confirm_expectation_change: true,
        change_note: `AI 增强断言（${jobId}）${p.note ? "：" + p.note : ""}`.slice(0, 300),
      });
      setState("saved");
      onSaved?.(p.case_id);
    } catch (err) {
      setError(errMsg(err));
      setState("");
    }
  };
  return (
    <li className="space-y-2 rounded-lg border border-border p-3">
      <div className="flex flex-wrap items-center gap-2">
        <StatusChip tone={proposalTone(p.status)}>{proposalLabel(tt, p.status)}</StatusChip>
        <Link href={`/api-automation/cases/${p.case_id}`} className="min-w-0 flex-1 truncate text-sm font-medium hover:underline">
          {p.case_name}
        </Link>
        {p.before && p.after && (
          <span className="flex items-center gap-1 text-xs">
            <StrengthChip s={p.before} />→<StrengthChip s={p.after} />
          </span>
        )}
      </div>
      {(p.added ?? 0) > 0 && (
        <div className="text-xs">
          {tt("aa.sx.added", "{{n}} checks added", "新增 {{n}} 条断言", { n: p.added ?? 0 })}
          {(p.pending ?? 0) > 0 && (
            <span className="ml-2 text-amber-700 dark:text-amber-400">
              {tt("aa.sx.pending", "{{n}} pending review (not counted until confirmed)", "其中 {{n}} 条待确认（确认前不计入强度）", { n: p.pending ?? 0 })}
            </span>
          )}
        </div>
      )}
      {p.note && (
        <div className="flex items-start gap-1 text-xs">
          <Sparkles className="mt-0.5 h-3 w-3 shrink-0 text-primary" />
          <span>{p.note}</span>
        </div>
      )}
      {p.reason && <div className="text-xs text-muted-foreground">{p.reason}</div>}
      {p.detail && <div className="font-mono text-[11px] text-muted-foreground">{p.detail}</div>}
      {p.status === "failed" && p.verification?.error && <div className="font-mono text-[11px] text-destructive">{p.verification.error}</div>}
      {(p.conflicts ?? []).length > 0 && (
        <InlineAlert tone="danger" title={tt("aa.sx.conflicts", "Doc / rule conflicts with the actual response — suspected defects", "文档/业务规则与实际响应冲突 —— 疑似缺陷")}>
          <ul className="mt-1 space-y-0.5 text-[11px]">
            {(p.conflicts ?? []).map((cf, i) => (
              <li key={i} className="flex items-start gap-1">
                <AlertTriangle className="mt-0.5 h-3 w-3 shrink-0" />
                <span className="break-all">
                  {cf.step}: <span className="font-mono">{checkText(cf.check)}</span>（{cf.source}
                  {cf.ref ? ` ${cf.ref}` : ""}）{cf.message ? ` — ${cf.message}` : ""}
                </span>
              </li>
            ))}
          </ul>
          <div className="mt-1 text-[11px]">
            {tt("aa.sx.conflictsHint", "These checks were left out of the proposal; verify the system or the rule.", "这些断言未放入方案，请核实系统实现或规则本身。")}
          </div>
        </InlineAlert>
      )}
      {(p.notes ?? []).length > 0 && (
        <ul className="list-disc pl-5 text-[11px] text-muted-foreground">
          {(p.notes ?? []).map((n, i) => (
            <li key={i}>{n}</li>
          ))}
        </ul>
      )}
      {p.diff && (
        <div>
          <button type="button" onClick={() => setShowDiff((v) => !v)} className="flex items-center gap-1 text-xs text-muted-foreground hover:text-foreground">
            {showDiff ? <ChevronDown className="h-3 w-3" /> : <ChevronRight className="h-3 w-3" />}
            {tt("aa.rp.diff", "Changes", "改动")}
          </button>
          {showDiff && <CodeBlock value={p.diff} maxHeight={280} className="mt-1" />}
        </div>
      )}
      {error && <InlineAlert tone="danger">{error}</InlineAlert>}
      {p.status === "verified" && p.content && (
        <Button size="sm" onClick={save} disabled={state !== ""}>
          {state === "saved"
            ? tt("aa.rp.saved", "Saved as a new version", "已保存为新版本")
            : state === "saving"
              ? tt("aa.saving", "Saving…", "保存中…")
              : tt("aa.rp.save", "Save as new version", "保存为新版本")}
        </Button>
      )}
    </li>
  );
}

function StrengthenJobView({ jobId, onSaved }: { jobId: string; onSaved?: (caseId: number) => void }) {
  const { tt } = useWaT();
  const [job, setJob] = useState<StrengthenJob | null>(null);
  const [error, setError] = useState("");
  const running = !job || job.status === "queued" || job.status === "running";
  const poll = useCallback(async () => {
    try {
      setJob(await getStrengthenJob(jobId));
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
    <div className="space-y-3">
      {error && <InlineAlert tone="danger">{error}</InlineAlert>}
      {job?.status === "error" && <InlineAlert tone="danger">{job.error}</InlineAlert>}
      <div className="flex flex-wrap items-center gap-3 text-sm">
        <span>{tt("aa.rp.progress", "{{done}} / {{total}} processed", "已处理 {{done}} / {{total}}", { done: st.done ?? 0, total: st.total ?? "…" })}</span>
        <StatusChip tone="success">{tt("aa.sx.nVerified", "{{n}} strengthened", "增强 {{n}}", { n: st.verified ?? 0 })}</StatusChip>
        {(st.skipped ?? 0) + (st.unchanged ?? 0) > 0 && (
          <StatusChip tone="neutral">{tt("aa.sx.nSkipped", "{{n}} skipped / unchanged", "跳过/无变化 {{n}}", { n: (st.skipped ?? 0) + (st.unchanged ?? 0) })}</StatusChip>
        )}
        {(st.failed ?? 0) > 0 && <StatusChip tone="warning">{tt("aa.sx.nFailed", "{{n}} not verified", "未通过 {{n}}", { n: st.failed ?? 0 })}</StatusChip>}
        {(st.skipped_over_limit ?? 0) > 0 && (
          <span className="text-xs text-muted-foreground">
            {tt("aa.rp.overLimit", "{{n}} more not processed (limit per run)", "另有 {{n}} 个超出单次上限未处理", { n: st.skipped_over_limit ?? 0 })}
          </span>
        )}
        <span className="ml-auto text-xs text-muted-foreground">{tt("aa.rp.tokens", "{{n}} tokens", "消耗 {{n}} tokens", { n: job?.tokens_used ?? 0 })}</span>
      </div>
      {running && <div className="text-xs text-muted-foreground">{lastLog || tt("aa.rp.queued", "Waiting…", "排队中…")}</div>}
      {proposals.length === 0 && running ? (
        <Skeleton className="h-24" />
      ) : (
        <ul className="space-y-2">
          {proposals.map((p) => (
            <ProposalCard key={p.case_id} p={p} jobId={jobId} onSaved={onSaved} />
          ))}
        </ul>
      )}
    </div>
  );
}

export function StrengthenLauncher({
  caseIds,
  defaultEnvId,
  onClose,
  onSaved,
}: {
  caseIds: number[];
  defaultEnvId?: number | null;
  onClose: () => void;
  onSaved?: (caseId: number) => void;
}) {
  const { tt } = useWaT();
  const [envId, setEnvId] = useState<number | null>(defaultEnvId ?? null);
  const [jobId, setJobId] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const start = async () => {
    if (envId == null) return;
    setBusy(true);
    setError("");
    try {
      setJobId((await startStrengthen(caseIds, envId)).job_id);
    } catch (err) {
      setError(errMsg(err));
    } finally {
      setBusy(false);
    }
  };
  return (
    <Dialog
      open
      onClose={onClose}
      size="xl"
      title={tt("aa.sx.title", "AI strengthen assertions", "AI 增强断言")}
      description={tt(
        "aa.sx.desc",
        "The case is run once; the AI then only adds checks (business code, key data, state changes via read-only steps). Every addition is re-verified; untraceable values are marked pending review. Nothing is saved until you confirm.",
        "先执行一次用例，AI 只做新增：业务码、关键数据、通过只读步骤校验状态变化。新增断言全部复验；无法溯源的期望值标记为待确认。确认之前不会保存任何改动。",
      )}
      footer={
        <>
          {!jobId && (
            <Button onClick={start} disabled={busy || envId == null}>
              <ShieldPlus className="mr-1.5 h-4 w-4" />
              {busy ? tt("aa.sx.starting", "Starting…", "启动中…") : tt("aa.sx.start", "Start ({{n}} cases)", "开始（{{n}} 个用例）", { n: caseIds.length })}
            </Button>
          )}
          <Button variant="ghost" onClick={onClose}>
            {tt("aa.close", "Close", "关闭")}
          </Button>
        </>
      }
    >
      <div className="space-y-3">
        {error && <InlineAlert tone="danger">{error}</InlineAlert>}
        {!jobId ? (
          <div className="space-y-2 text-sm">
            <div className="text-xs text-muted-foreground">
              {tt("aa.sx.envHint", "Environment to run and verify in (writes happen there — use a test environment).", "用于执行与复验的环境（会真实调用接口，请使用测试环境）。")}
            </div>
            <EnvSelect value={envId} onChange={setEnvId} allowNone={false} className="min-w-[260px]" />
            {caseIds.length > 10 && (
              <InlineAlert tone="warning">{tt("aa.sx.limit", "Only the first 10 cases are processed per job.", "单次最多处理前 10 个用例。")}</InlineAlert>
            )}
            <div className="text-xs text-muted-foreground">
              {tt("aa.sx.levels", "Target: at least {{lvl}}.", "目标：至少达到「{{lvl}}」。", { lvl: strengthLabel(tt, "business") })}
            </div>
          </div>
        ) : (
          <StrengthenJobView jobId={jobId} onSaved={onSaved} />
        )}
      </div>
    </Dialog>
  );
}
