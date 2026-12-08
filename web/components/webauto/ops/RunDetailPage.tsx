"use client";

/**
 * `/automation/runs/[id]` — the execution report (R2/R3/R4/R5).
 *
 * Summary bar (verdict counts, environment, trigger, duration), the list of
 * script items, and per item: failing tests with their errors, attempts with
 * screenshot / video / trace / page snapshot, the raw log, and the follow-ups a
 * tester actually needs — AI repair from *this* failure, re-run failed only,
 * open the script. Polls while the execution is active.
 */
import Link from "next/link";
import { useRouter } from "next/navigation";
import { useCallback, useEffect, useMemo, useState } from "react";
import { ChevronRight, ExternalLink, FileText, Film, Image as ImageIcon, RotateCcw, Sparkles, Square, Trash2, Waypoints } from "lucide-react";

import { apiFetch } from "@/shared/api/client";
import { Button, ConfirmDialog, EmptyState, InlineAlert, Skeleton, cn } from "@/shared/ui";
import {
  artifactUrl,
  cancelExecRun,
  deleteExecRuns,
  getExecRun,
  getScript,
  rerunExecRun,
  type ExecArtifact,
  type ExecItem,
  type ExecRun,
} from "@/lib/webauto-ops-api";
import type { WebScript } from "@/lib/webauto-types";
import { useWaT } from "./i18n";
import { AutomationShell, Card, ExecStatusChip, fmtBytes, fmtDuration, fmtTime, runDuration, stripAnsi, triggerLabel, usePolling } from "./shared";
import { RepairDialog } from "./ScriptDetailPage";
import { TraceViewer } from "./TraceViewer";

function StatsBar({ run }: { run: ExecRun }) {
  const s = run.stats;
  const total = Math.max(1, s.total ?? 0);
  const seg = (n: number | undefined, cls: string) =>
    n ? <span className={cls} style={{ width: `${(n / total) * 100}%` }} /> : null;
  const passedClean = (s.passed ?? 0) - (s.flaky ?? 0);
  return (
    <div className="flex h-2 w-full overflow-hidden rounded-full bg-muted">
      {seg(passedClean > 0 ? passedClean : 0, "bg-emerald-500")}
      {seg(s.flaky, "bg-amber-400")}
      {seg(s.failed, "bg-red-500")}
      {seg(s.error, "bg-red-800")}
      {seg(s.cancelled, "bg-muted-foreground/40")}
    </div>
  );
}

function ContextView({ url }: { url: string }) {
  const [text, setText] = useState("");
  useEffect(() => {
    apiFetch(url)
      .then((res) => (res.ok ? res.text() : ""))
      .then(setText)
      .catch(() => setText(""));
  }, [url]);
  return <pre className="max-h-96 overflow-auto whitespace-pre-wrap rounded-lg bg-muted/40 p-3 font-mono text-[11px]">{text || "…"}</pre>;
}

function ItemDetail({ run, item, onRepair }: { run: ExecRun; item: ExecItem; onRepair: () => void }) {
  const { tt } = useWaT();
  const attempts = useMemo(() => {
    const map = new Map<number, ExecArtifact[]>();
    for (const a of item.artifacts ?? []) {
      if (!map.has(a.attempt)) map.set(a.attempt, []);
      map.get(a.attempt)!.push(a);
    }
    return [...map.entries()].sort((a, b) => b[0] - a[0]);
  }, [item.artifacts]);
  const [attempt, setAttempt] = useState<number>(attempts[0]?.[0] ?? 1);
  const [view, setView] = useState<"trace" | "screenshot" | "video" | "context" | "log">("trace");
  useEffect(() => {
    setAttempt(attempts[0]?.[0] ?? 1);
  }, [item.id, attempts]);
  const current = attempts.find(([n]) => n === attempt)?.[1] ?? [];
  const byKind = (kind: string) => current.filter((a) => a.kind === kind);
  const trace = byKind("trace")[0];
  const shots = byKind("screenshot");
  const videos = byKind("video");
  const context = byKind("context")[0];
  useEffect(() => {
    setView(trace ? "trace" : shots.length ? "screenshot" : "log");
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [item.id, attempt]);

  const failing = (item.report.tests ?? []).filter((t) => t.status !== "passed" && t.status !== "skipped");
  const failed = ["failed", "error", "timeout"].includes(item.status);

  const views: Array<{ key: typeof view; label: string; icon: React.ReactNode; show: boolean }> = [
    { key: "trace", label: "Trace", icon: <Waypoints className="h-3.5 w-3.5" />, show: Boolean(trace) },
    { key: "screenshot", label: tt("wa.report.screenshot", "Screenshot", "截图"), icon: <ImageIcon className="h-3.5 w-3.5" />, show: shots.length > 0 },
    { key: "video", label: tt("wa.report.video", "Video", "录像"), icon: <Film className="h-3.5 w-3.5" />, show: videos.length > 0 },
    { key: "context", label: tt("wa.report.context", "Page snapshot", "页面快照"), icon: <FileText className="h-3.5 w-3.5" />, show: Boolean(context) },
    { key: "log", label: tt("wa.report.log", "Log", "日志"), icon: <FileText className="h-3.5 w-3.5" />, show: true },
  ];

  return (
    <div className="space-y-3">
      <div className="flex flex-wrap items-start justify-between gap-2">
        <div className="min-w-0">
          <h3 className="flex items-center gap-2 font-semibold">
            <ExecStatusChip status={item.flaky ? "flaky" : item.status} />
            <span className="truncate">{item.script_title}</span>
          </h3>
          <p className="mt-0.5 text-xs text-muted-foreground">
            v{item.script_version} · {item.language} · {fmtDuration(item.duration_s)} · {tt("wa.report.attempts", "{{n}} attempt(s)", "尝试 {{n}} 次", { n: item.attempts })}
            {item.report.attempts && item.report.attempts.length > 1 && ` (${item.report.attempts.join(" → ")})`}
          </p>
        </div>
        <div className="flex gap-1">
          <Link href={`/automation/scripts/${item.script_id}`}>
            <Button size="sm" variant="ghost" icon={<ExternalLink className="h-3.5 w-3.5" />}>{tt("wa.report.openScript", "Open script", "打开脚本")}</Button>
          </Link>
          {failed && (
            <Button size="sm" variant="secondary" icon={<Sparkles className="h-3.5 w-3.5" />} onClick={onRepair}>
              {tt("wa.script.repair", "AI repair", "AI 修复")}
            </Button>
          )}
        </div>
      </div>

      {item.flaky && (
        <InlineAlert tone="warning">
          {tt("wa.report.flakyNote", "Failed first, passed on retry — likely a timing or data dependency. Worth hardening the waits.", "首次失败、重试后通过——多半是时序或数据依赖问题，建议加固等待条件。")}
        </InlineAlert>
      )}

      {failing.length > 0 ? (
        <ul className="space-y-2">
          {failing.map((test, i) => (
            <li key={i} className="rounded-lg border border-red-500/30 bg-red-500/5 p-3">
              <p className="text-sm font-medium text-red-700 dark:text-red-300">{test.title}</p>
              {test.error && <pre className="mt-1 whitespace-pre-wrap break-words font-mono text-[11px] text-red-700/90 dark:text-red-300/90">{stripAnsi(test.error)}</pre>}
            </li>
          ))}
        </ul>
      ) : item.error ? (
        <pre className="whitespace-pre-wrap rounded-lg border border-red-500/30 bg-red-500/5 p-3 font-mono text-[11px] text-red-700 dark:text-red-300">{stripAnsi(item.error)}</pre>
      ) : null}

      {(item.report.tests ?? []).length > 0 && (
        <details className="rounded-lg border border-border" open={!failing.length}>
          <summary className="cursor-pointer px-3 py-2 text-sm font-medium">
            {tt("wa.report.tests", "Tests ({{p}}/{{n}} passed)", "测试用例（{{p}}/{{n}} 通过）", { p: item.report.stats?.passed ?? 0, n: item.report.stats?.total ?? item.report.tests?.length ?? 0 })}
          </summary>
          <ul className="divide-y divide-border border-t border-border text-xs">
            {(item.report.tests ?? []).map((test, i) => (
              <li key={i} className="flex items-center justify-between gap-2 px-3 py-1.5">
                <span className="flex min-w-0 items-center gap-2">
                  <span className={cn("h-2 w-2 shrink-0 rounded-full", test.status === "passed" ? "bg-emerald-500" : test.status === "skipped" ? "bg-muted-foreground/40" : "bg-red-500")} />
                  <span className="truncate">{test.title}</span>
                </span>
                <span className="shrink-0 tabular-nums text-muted-foreground">{test.duration_ms}ms</span>
              </li>
            ))}
          </ul>
        </details>
      )}

      <Card className="space-y-3 p-3">
        <div className="flex flex-wrap items-center gap-2">
          {attempts.length > 1 && (
            <div className="flex items-center gap-1 rounded-lg bg-muted p-0.5 text-xs">
              {attempts.map(([n]) => (
                <button key={n} type="button" onClick={() => setAttempt(n)} className={cn("rounded-md px-2 py-1", attempt === n ? "bg-background font-medium shadow-sm" : "text-muted-foreground")}>
                  {tt("wa.report.attemptN", "Attempt {{n}}", "第 {{n}} 次", { n })}
                </button>
              ))}
            </div>
          )}
          <div className="flex flex-wrap items-center gap-1 text-xs">
            {views.filter((v) => v.show).map((v) => (
              <button key={v.key} type="button" onClick={() => setView(v.key)} className={cn("flex items-center gap-1 rounded-md border px-2 py-1", view === v.key ? "border-primary bg-primary/5 text-foreground" : "border-border text-muted-foreground hover:text-foreground")}>
                {v.icon}
                {v.label}
              </button>
            ))}
          </div>
        </div>
        {view === "trace" && trace && <TraceViewer runId={run.id} itemId={item.id} name={trace.name} />}
        {view === "screenshot" && (
          <div className="space-y-2">
            {shots.map((shot) => (
              <a key={shot.name} href={artifactUrl(run.id, item.id, shot.name)} target="_blank" rel="noreferrer">
                {/* eslint-disable-next-line @next/next/no-img-element */}
                <img src={artifactUrl(run.id, item.id, shot.name)} alt={shot.name} className="w-full rounded-lg border border-border" />
              </a>
            ))}
          </div>
        )}
        {view === "video" &&
          videos.map((video) => (
            <video key={video.name} src={artifactUrl(run.id, item.id, video.name)} controls className="w-full rounded-lg border border-border bg-black" />
          ))}
        {view === "context" && context && <ContextView url={artifactUrl(run.id, item.id, context.name)} />}
        {view === "log" && <pre className="max-h-[480px] overflow-auto whitespace-pre-wrap rounded-lg bg-muted/40 p-3 font-mono text-[11px]">{item.log_tail || "—"}</pre>}
        {current.length > 0 && (
          <div className="flex flex-wrap gap-3 border-t border-border pt-2 text-[11px] text-muted-foreground">
            {current.map((a) => (
              <a key={a.name} href={artifactUrl(run.id, item.id, a.name)} download className="hover:text-primary">
                {a.name.replace(/^a\d+-/, "")} · {fmtBytes(a.size)}
              </a>
            ))}
          </div>
        )}
      </Card>
    </div>
  );
}

export default function RunDetailPage({ runId }: { runId: string }) {
  const { tt, lang } = useWaT();
  const router = useRouter();
  const [run, setRun] = useState<ExecRun | null>(null);
  const [error, setError] = useState("");
  const [selected, setSelected] = useState<number | null>(null);
  const [busy, setBusy] = useState("");
  const [confirmDelete, setConfirmDelete] = useState(false);
  const [repair, setRepair] = useState<{ script: WebScript; itemId: number } | null>(null);

  const load = useCallback(async () => {
    try {
      const data = await getExecRun(runId);
      setRun(data);
      setError("");
      setSelected((prev) => {
        if (prev != null && data.items?.some((i) => i.id === prev)) return prev;
        const firstBad = data.items?.find((i) => ["failed", "error", "timeout"].includes(i.status) || i.flaky);
        return (firstBad ?? data.items?.[0])?.id ?? null;
      });
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err));
    }
  }, [runId]);
  useEffect(() => {
    load();
  }, [load]);
  const active = run ? run.status === "queued" || run.status === "running" : false;
  usePolling(load, 2000, active);

  const act = async (kind: string, fn: () => Promise<unknown>) => {
    setBusy(kind);
    try {
      await fn();
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err));
    } finally {
      setBusy("");
    }
  };

  if (!run) {
    return (
      <AutomationShell title={error ? tt("wa.report.notFound", "Execution not found", "执行记录不存在") : "…"}>
        {error ? <InlineAlert tone="danger">{error}</InlineAlert> : <Skeleton className="h-96 rounded-xl" />}
      </AutomationShell>
    );
  }

  const items = run.items ?? [];
  const item = items.find((i) => i.id === selected) ?? null;
  const badCount = items.filter((i) => ["failed", "error", "timeout", "cancelled"].includes(i.status)).length;
  const s = run.stats;

  return (
    <AutomationShell
      breadcrumb={
        <>
          <ChevronRight className="h-3 w-3" />
          <Link href="/automation/runs" className="hover:text-foreground">{tt("wa.nav.runs", "Executions", "执行记录")}</Link>
          <ChevronRight className="h-3 w-3" />
          <span className="font-mono">{run.id}</span>
        </>
      }
      title={
        <span className="flex items-center gap-2">
          <ExecStatusChip status={run.status} />
          {run.title || run.id}
        </span>
      }
      subtitle={
        <span className="flex flex-wrap gap-x-3 gap-y-1 text-xs">
          {run.suite && (
            <Link href={`/automation/suites?open=${run.suite.id}`} className="text-primary hover:underline">
              {tt("wa.report.suite", "Suite: {{name}}", "套件：{{name}}", { name: run.suite.name })}
            </Link>
          )}
          <span>{run.env ? `${run.env.name} · ${run.env.base_url}` : tt("wa.report.noEnv", "Script default environment", "脚本默认环境")}</span>
          <span>{triggerLabel(tt, run.trigger)} · {run.triggered_by}</span>
          <span>{fmtTime(run.created_at, lang)}</span>
          <span>{tt("wa.report.duration", "Duration {{d}}", "耗时 {{d}}", { d: fmtDuration(runDuration(run)) })}</span>
          {run.retries > 0 && <span>{tt("wa.report.retries", "Retries {{n}}", "重试 {{n}} 次", { n: run.retries })}</span>}
        </span>
      }
      actions={
        <>
          {active ? (
            <Button size="sm" variant="secondary" icon={<Square className="h-4 w-4" />} loading={busy === "cancel"} onClick={() => act("cancel", () => cancelExecRun(run.id).then(load))}>
              {tt("wa.report.cancel", "Cancel", "取消执行")}
            </Button>
          ) : (
            <>
              {badCount > 0 && (
                <Button size="sm" variant="secondary" icon={<RotateCcw className="h-4 w-4" />} loading={busy === "rerunFailed"} onClick={() => act("rerunFailed", async () => { const r = await rerunExecRun(run.id, true); router.push(`/automation/runs/${r.run_id}`); })}>
                  {tt("wa.report.rerunFailed", "Re-run failed ({{n}})", "仅重跑失败（{{n}}）", { n: badCount })}
                </Button>
              )}
              <Button size="sm" variant="ghost" icon={<RotateCcw className="h-4 w-4" />} loading={busy === "rerun"} onClick={() => act("rerun", async () => { const r = await rerunExecRun(run.id, false); router.push(`/automation/runs/${r.run_id}`); })}>
                {tt("wa.report.rerun", "Re-run all", "全部重跑")}
              </Button>
              <Button size="sm" variant="ghost" icon={<Trash2 className="h-4 w-4" />} onClick={() => setConfirmDelete(true)}>
                {tt("wa.common.delete", "Delete", "删除")}
              </Button>
            </>
          )}
        </>
      }
    >
      <div className="space-y-4">
        {error && <InlineAlert tone="danger">{error}</InlineAlert>}
        {run.error && <InlineAlert tone="danger">{run.error}</InlineAlert>}
        <Card className="space-y-2">
          <div className="flex flex-wrap items-center gap-x-5 gap-y-1 text-sm">
            <span className="text-2xl font-semibold tabular-nums">
              {s.passed ?? 0}
              <span className="text-base text-muted-foreground">/{s.total ?? 0}</span>
            </span>
            <span className="text-emerald-600 dark:text-emerald-400">{tt("wa.status.passed", "Passed", "通过")} {s.passed ?? 0}</span>
            <span className="text-red-600 dark:text-red-400">{tt("wa.status.failed", "Failed", "失败")} {s.failed ?? 0}</span>
            {(s.error ?? 0) > 0 && <span className="text-red-800 dark:text-red-300">{tt("wa.status.error", "Error", "异常")} {s.error}</span>}
            {(s.flaky ?? 0) > 0 && <span className="text-amber-600">{tt("wa.status.flaky", "Flaky", "不稳定")} {s.flaky}</span>}
            {(s.cancelled ?? 0) > 0 && <span className="text-muted-foreground">{tt("wa.status.cancelled", "Cancelled", "已取消")} {s.cancelled}</span>}
          </div>
          <StatsBar run={run} />
        </Card>

        {items.length === 0 ? (
          <EmptyState compact title={tt("wa.report.noItems", "No scripts in this execution", "本次执行没有脚本")} />
        ) : (
          <div className="grid gap-4 lg:grid-cols-[280px_minmax(0,1fr)]">
            <ul className="space-y-1 lg:max-h-[calc(100vh-320px)] lg:overflow-y-auto">
              {items.map((it) => (
                <li key={it.id}>
                  <button
                    type="button"
                    onClick={() => setSelected(it.id)}
                    className={cn("w-full rounded-lg border px-3 py-2 text-left transition-colors", it.id === selected ? "border-primary bg-primary/5" : "border-border hover:bg-muted/40")}
                  >
                    <div className="flex items-center justify-between gap-2">
                      <ExecStatusChip status={it.flaky ? "flaky" : it.status} />
                      <span className="text-xs tabular-nums text-muted-foreground">{fmtDuration(it.duration_s)}</span>
                    </div>
                    <p className="mt-1 truncate text-sm font-medium">{it.script_title}</p>
                    {it.error && <p className="mt-0.5 line-clamp-2 text-[11px] text-red-600/90 dark:text-red-400/90">{stripAnsi(it.error).split("\n")[0]}</p>}
                  </button>
                </li>
              ))}
            </ul>
            <div className="min-w-0">
              {item ? (
                item.status === "queued" || item.status === "running" ? (
                  <div className="space-y-2">
                    <ExecStatusChip status={item.status} />
                    <p className="text-sm text-muted-foreground">{tt("wa.report.waiting", "Waiting for this script to finish…", "等待该脚本执行完成…")}</p>
                  </div>
                ) : (
                  <ItemDetail
                    run={run}
                    item={item}
                    onRepair={async () => {
                      try {
                        setRepair({ script: await getScript(item.script_id), itemId: item.id });
                      } catch (err) {
                        setError(err instanceof Error ? err.message : String(err));
                      }
                    }}
                  />
                )
              ) : null}
            </div>
          </div>
        )}
      </div>
      {repair && (
        <RepairDialog
          script={repair.script}
          open
          from={{ run_id: run.id, item_id: repair.itemId }}
          onClose={() => setRepair(null)}
          onApplied={() => router.push(`/automation/scripts/${repair.script.id}`)}
        />
      )}
      <ConfirmDialog
        open={confirmDelete}
        tone="danger"
        title={tt("wa.report.deleteQ", "Delete this execution and its artefacts?", "删除该执行记录及其产物？")}
        confirmLabel={tt("wa.common.delete", "Delete", "删除")}
        cancelLabel={tt("wa.common.cancel", "Cancel", "取消")}
        onConfirm={async () => {
          await deleteExecRuns([run.id]).catch(() => undefined);
          router.push("/automation/runs");
        }}
        onCancel={() => setConfirmDelete(false)}
      />
    </AutomationShell>
  );
}
