"use client";

/**
 * One execution (执行详情): status, live phone screen while running, each flow's steps,
 * screenshots / logs / video evidence, the failure triage summary and linked findings.
 */
import Link from "next/link";
import { useRouter } from "next/navigation";
import { useEffect, useRef, useState } from "react";
import { CheckCircle2, ChevronDown, ChevronRight, Download, Loader2, Square, Trash2, XCircle } from "lucide-react";

import { Button, Dialog, InlineAlert } from "@/shared/ui";
import * as api from "@/lib/appauto-api";
import { AppShell, AuthImage, Card, Crumb, RunStatusChip, StatCard, Totals, fmtAt, fmtMs, usePolling, useLoad, useToast, useWaT, type WaT } from "./shared";

type Json = api.Json;

export default function RunDetailPage({ runId }: { runId: string }) {
  const { tt, lang } = useWaT();
  const router = useRouter();
  const [toast, show] = useToast();
  const run = useLoad(() => api.getRun(runId), [runId]);
  const r = run.data;
  const activeRun = r?.status === "queued" || r?.status === "running";
  usePolling(() => void run.reload(), 3000, !!activeRun);
  const [preview, setPreview] = useState("");

  if (!r)
    return (
      <AppShell title="…" breadcrumb={<Crumb href="/app-automation/runs">{tt("ap.nav.runs", "Executions", "执行记录")}</Crumb>}>
        {run.error ? <InlineAlert tone="danger">{run.error}</InlineAlert> : <Loader2 className="h-5 w-5 animate-spin" />}
      </AppShell>
    );

  const t = r.totals || {};
  return (
    <AppShell
      title={
        <span className="flex items-center gap-2">
          {r.project?.name} #{r.seq} <RunStatusChip status={r.status} />
        </span>
      }
      subtitle={[`v${r.version_seq}`, r.env_name, r.device?.label || r.device?.serial || r.node_name, r.created_by_name, fmtAt(r.created_at, lang)].filter(Boolean).join(" · ")}
      breadcrumb={
        <>
          <Crumb href="/app-automation/runs">{tt("ap.nav.runs", "Executions", "执行记录")}</Crumb>
          <Crumb>#{r.seq}</Crumb>
        </>
      }
      actions={
        <>
          <Link href={`/app-automation/projects?id=${r.project_id}`} className="rounded-lg border border-border px-3 py-1.5 text-sm hover:bg-muted">
            {tt("ap.run.project", "Project", "项目")}
          </Link>
          {!activeRun && (
            <a href={api.junitUrl(r.id)} className="inline-flex items-center gap-1 rounded-lg border border-border px-3 py-1.5 text-sm hover:bg-muted">
              <Download className="h-4 w-4" />
              JUnit
            </a>
          )}
          {activeRun ? (
            <Button
              variant="danger"
              onClick={async () => {
                try {
                  await api.cancelRun(r.id);
                  void run.reload();
                } catch (e) {
                  show(api.errText(e), "danger");
                }
              }}
            >
              <Square className="h-4 w-4" />
              {tt("ap.run.cancel", "Cancel", "取消执行")}
            </Button>
          ) : (
            <Button
              variant="ghost"
              onClick={async () => {
                if (!window.confirm(tt("ap.run.delConfirm", "Delete this run and its evidence?", "删除这次执行和它的截图、日志？"))) return;
                try {
                  await api.deleteRun(r.id);
                  router.push("/app-automation/runs");
                } catch (e) {
                  show(api.errText(e), "danger");
                }
              }}
            >
              <Trash2 className="h-4 w-4" />
            </Button>
          )}
        </>
      }
    >
      {toast}
      <div className="space-y-4">
        {r.error && <InlineAlert tone="danger">{r.error}</InlineAlert>}
        {r.preflight?.message && <InlineAlert tone="warning">{r.preflight.message}</InlineAlert>}
        <div className="grid grid-cols-2 gap-3 md:grid-cols-5">
          <StatCard label={tt("ap.run.total", "Flows", "流程")} value={t.total ?? "—"} />
          <StatCard label={tt("ap.status.passed", "Passed", "通过")} value={t.passed ?? "—"} tone="success" />
          <StatCard label={tt("ap.status.failed", "Failed", "失败")} value={t.failed ?? "—"} tone={(t.failed ?? 0) > 0 ? "danger" : undefined} />
          <StatCard label={tt("ap.status.flaky", "Flaky", "重试后通过")} value={t.flaky ?? "—"} tone={(t.flaky ?? 0) > 0 ? "warning" : undefined} />
          <StatCard label={tt("ap.runs.duration", "Duration", "耗时")} value={fmtMs(r.duration_ms)} hint={t.pass_rate != null ? tt("ap.projects.passRate", "pass {{n}}%", "通过率 {{n}}%", { n: t.pass_rate }) : undefined} />
        </div>
        {r.gate && r.gate.state !== "none" && (
          <InlineAlert tone={r.gate.state === "passed" ? "success" : r.gate.state === "failed" ? "danger" : "info"} title={tt("ap.run.gate", "Quality gate", "质量门禁")}>
            {r.gate.state === "pending"
              ? tt("ap.run.gatePending", "Judged when the run finishes", "执行结束时判定")
              : (r.gate.checks || []).map((c: Json) => `${c.passed ? "✓" : "✗"} ${c.expect || c.rule}（${c.actual ?? ""}）`).join("；") || (r.gate.state === "passed" ? tt("ap.run.gateOk", "Passed", "放行") : "—")}
          </InlineAlert>
        )}

        {activeRun && <LiveScreen runId={r.id} status={r.status} />}
        {activeRun && r.log_tail && <pre className="max-h-48 overflow-auto rounded-xl bg-muted p-3 font-mono text-[11px]">{r.log_tail}</pre>}

        {r.failures && (
          <Card className="space-y-1 text-sm">
            <b>{tt("ap.run.triage", "Failure triage", "失败分析")}</b>
            <div className="flex flex-wrap gap-3 text-xs text-muted-foreground">
              <span>{tt("ap.run.failTotal", "{{n}} failing", "{{n}} 条失败", { n: r.failures.total })}</span>
              <span>{tt("ap.run.causes", "{{n}} distinct causes", "{{n}} 个不同原因", { n: r.failures.causes })}</span>
              <span>{tt("ap.run.new", "{{n}} new", "{{n}} 条新出现", { n: r.failures.new })}</span>
              <span>{tt("ap.run.known", "{{n}} known", "{{n}} 条已知", { n: r.failures.known })}</span>
            </div>
            <div className="flex flex-wrap gap-2 text-xs">
              {Object.entries(r.failures.suggest || {})
                .filter(([, n]) => (n as number) > 0)
                .map(([k, n]) => (
                  <span key={k} className="rounded bg-muted px-1.5 py-0.5">
                    {categoryLabel(tt, k)} {String(n)}
                  </span>
                ))}
            </div>
          </Card>
        )}

        <div className="space-y-2">
          {(r.results || []).map((x: Json) => (
            <ResultRow key={x.id} run={r} x={x} onPreview={setPreview} />
          ))}
          {(r.results || []).length === 0 && !activeRun && <div className="text-sm text-muted-foreground">{tt("ap.run.noResults", "No results were reported.", "没有上报结果。")}</div>}
        </div>

        {(r.findings || []).length > 0 && (
          <Card className="space-y-2">
            <b className="text-sm">{tt("ap.nav.findings", "Findings", "问题")}</b>
            {(r.findings || []).map((f: Json) => (
              <Link key={f.id} href={`/app-automation/findings?id=${f.id}`} className="flex items-center gap-2 text-sm hover:text-primary">
                <span className="font-mono text-xs">{f.code}</span>
                <span className="truncate">{f.title}</span>
                <span className="ml-auto text-xs text-muted-foreground">{categoryLabel(tt, f.category)}</span>
              </Link>
            ))}
          </Card>
        )}
      </div>
      <Dialog open={!!preview} title={tt("ap.run.screenshot", "Screenshot", "截图")} onClose={() => setPreview("")} size="lg">
        {/* eslint-disable-next-line @next/next/no-img-element */}
        {preview && <img src={preview} alt="" className="mx-auto max-h-[75vh]" />}
      </Dialog>
    </AppShell>
  );
}

function LiveScreen({ runId, status }: { runId: string; status: string }) {
  const { tt } = useWaT();
  const [url, setUrl] = useState("");
  const [on, setOn] = useState(true);
  const since = useRef(0);
  const [slow, setSlow] = useState(false);
  useEffect(() => {
    if (!on || status !== "running") return;
    let alive = true;
    let timer: ReturnType<typeof setTimeout>;
    if (!since.current) since.current = Date.now();
    const loop = async () => {
      try {
        const b = await api.runScreenBlob(runId);
        if (!alive) return;
        const u = URL.createObjectURL(b);
        setUrl((old) => {
          if (old) URL.revokeObjectURL(old);
          return u;
        });
      } catch {
        setSlow(Date.now() - since.current > 20000);
      }
      if (alive) timer = setTimeout(loop, 1500);
    };
    void loop();
    return () => {
      alive = false;
      clearTimeout(timer);
    };
  }, [runId, status, on]);
  return (
    <Card className="flex flex-col items-start gap-2">
      <div className="flex items-center gap-3 text-sm">
        <b>{tt("ap.run.screen", "Phone screen", "手机画面")}</b>
        <button type="button" className="text-xs text-primary hover:underline" onClick={() => setOn(!on)}>
          {on ? tt("ap.run.screenOff", "Pause", "暂停") : tt("ap.run.screenOn", "Resume", "继续")}
        </button>
      </div>
      {status !== "running" ? (
        <div className="text-xs text-muted-foreground">{tt("ap.assist.sampleWait", "Queued; waiting for the helper to pick it up…", "示例已排队，等助手领取…")}</div>
      ) : url ? (
        // eslint-disable-next-line @next/next/no-img-element
        <img src={url} alt="" className="max-h-[60vh] rounded-lg border border-border" />
      ) : (
        <div className="text-xs text-muted-foreground">{slow ? tt("ap.run.screenNone", "The helper sends no picture (older helper or screen capture blocked).", "助手没有传画面（助手版本较旧，或者截屏被禁止）。") : tt("ap.run.screenWait", "Waiting for the first picture…", "等第一张画面…")}</div>
      )}
      <div className="text-xs text-muted-foreground">{tt("ap.run.screenHint", "Refreshed every couple of seconds while the flow runs; not recorded.", "执行时每隔一两秒刷新一次；不录制。")}</div>
    </Card>
  );
}

function ResultRow({ run, x, onPreview }: { run: Json; x: Json; onPreview: (u: string) => void }) {
  const { tt } = useWaT();
  const [open, setOpen] = useState(x.status === "failed");
  const steps: Json[] = x.ext?.steps || [];
  return (
    <div className="rounded-xl border border-border">
      <button type="button" onClick={() => setOpen(!open)} className="flex w-full items-center gap-2 px-3 py-2 text-left text-sm">
        {open ? <ChevronDown className="h-4 w-4" /> : <ChevronRight className="h-4 w-4" />}
        <RunStatusChip status={x.status} />
        <span className="min-w-0 flex-1 truncate">{x.title || x.case_key}</span>
        {x.change && <span className="rounded bg-muted px-1.5 text-[11px]">{changeLabel(tt, x.change)}</span>}
        {x.retries > 0 && <span className="text-xs text-muted-foreground">{tt("ap.run.retries", "{{n}} retries", "重试 {{n}} 次", { n: x.retries })}</span>}
        <span className="text-xs text-muted-foreground">{fmtMs(x.duration_ms)}</span>
      </button>
      {open && (
        <div className="space-y-3 border-t border-border px-3 py-3 text-sm">
          <div className="font-mono text-xs text-muted-foreground">{x.file}</div>
          {x.error && <pre className="whitespace-pre-wrap rounded-md bg-destructive/10 p-2 text-xs text-destructive">{x.error}</pre>}
          {x.diag?.reason && (
            <div className="text-xs">
              <b>{tt("ap.run.diag", "First guess", "初步判断")}：</b>
              {categoryLabel(tt, x.diag.category)} · {x.diag.reason}
            </div>
          )}
          {x.streak?.failed > 1 && <div className="text-xs text-amber-600 dark:text-amber-400">{x.streak.never_passed ? tt("ap.run.neverPassed", "Never passed since the first run", "从第一次执行起就没有通过过") : tt("ap.run.streak", "Failed {{n}} runs in a row", "已连续失败 {{n}} 次", { n: x.streak.failed })}</div>}
          {steps.length > 0 && (
            <ol className="space-y-0.5 text-xs">
              {steps.map((s, i) => (
                <li key={i} className="flex items-start gap-1.5">
                  {s.ok ? <CheckCircle2 className="mt-0.5 h-3 w-3 shrink-0 text-emerald-500" /> : <XCircle className="mt-0.5 h-3 w-3 shrink-0 text-red-500" />}
                  <span className="font-mono">{s.name}</span>
                  <span className="text-muted-foreground">{s.detail}</span>
                  {s.ms ? <span className="ml-auto text-muted-foreground">{s.ms} ms</span> : null}
                </li>
              ))}
            </ol>
          )}
          {(x.evidence || []).length > 0 && (
            <div className="flex flex-wrap items-start gap-2">
              {(x.evidence as Json[]).map((ev, i) =>
                ev.kind === "screenshot" ? (
                  <AuthImage key={i} path={`/v1/exec/runs/${run.id}/evidence/${x.id}/${i}`} alt={ev.name} className="h-48 w-auto rounded-md border border-border" onClick={onPreview} />
                ) : (
                  <EvidenceButton key={i} run={run} x={x} i={i} ev={ev} />
                ),
              )}
            </div>
          )}
          {!x.error && !(x.evidence || []).length && !steps.length && <div className="text-xs text-muted-foreground">{tt("ap.run.noDetail", "No details recorded", "没有记录细节")}</div>}
        </div>
      )}
    </div>
  );
}

function EvidenceButton({ run, x, i, ev }: { run: Json; x: Json; i: number; ev: Json }) {
  const [busy, setBusy] = useState(false);
  return (
    <Button
      size="sm"
      variant="secondary"
      disabled={busy}
      onClick={async () => {
        setBusy(true);
        try {
          const b = await api.evidenceBlob(run.id, x.id, i);
          const u = URL.createObjectURL(b);
          const a = document.createElement("a");
          a.href = u;
          a.download = ev.name || `evidence-${i}`;
          a.click();
          setTimeout(() => URL.revokeObjectURL(u), 5000);
        } finally {
          setBusy(false);
        }
      }}
    >
      <Download className="h-3 w-3" />
      {ev.name}
    </Button>
  );
}

export function categoryLabel(tt: WaT, k: string): string {
  switch (k) {
    case "product_defect":
      return tt("ap.cat.product", "Product defect", "产品缺陷");
    case "script_issue":
      return tt("ap.cat.script", "Script issue", "脚本问题");
    case "environment":
      return tt("ap.cat.env", "Environment", "环境问题");
    case "test_data":
      return tt("ap.cat.data", "Test data", "测试数据");
    case "flaky":
      return tt("ap.cat.flaky", "Flaky", "不稳定");
    default:
      return tt("ap.cat.unknown", "Undecided", "待判断");
  }
}

function changeLabel(tt: WaT, k: string): string {
  switch (k) {
    case "new_failure":
      return tt("ap.change.newFailure", "newly failing", "新失败");
    case "fixed":
      return tt("ap.change.fixed", "fixed", "已修复");
    case "new_case":
      return tt("ap.change.new", "new flow", "新增");
    case "still_failing":
      return tt("ap.change.still", "still failing", "仍然失败");
    default:
      return k;
  }
}
