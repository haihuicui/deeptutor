"use client";

/**
 * `/automation/runs` — every execution (manual, scheduled, CI, re-run) in one
 * list (R2). Status / suite filters live in the URL; the list auto-refreshes
 * while anything is queued or running.
 */
import Link from "next/link";
import { useRouter, useSearchParams } from "next/navigation";
import { useCallback, useEffect, useState } from "react";
import { ListChecks, RefreshCw, Trash2 } from "lucide-react";

import { Button, ConfirmDialog, EmptyState, InlineAlert, Select, Skeleton, cn } from "@/shared/ui";
import { deleteExecRuns, listExecRuns, listSuites, type ExecRun, type WaSuite } from "@/lib/webauto-ops-api";
import { useWaT } from "./i18n";
import { AutomationShell, ExecStatusChip, fmtDuration, fmtTime, runDuration, triggerLabel, usePolling } from "./shared";

const PAGE = 30;

export default function RunsPage() {
  const { tt, lang } = useWaT();
  const router = useRouter();
  const params = useSearchParams();
  const status = params.get("status") ?? "";
  const suite = params.get("suite") ?? "";
  const page = Math.max(0, Number(params.get("page") || 0));
  const [runs, setRuns] = useState<ExecRun[]>([]);
  const [total, setTotal] = useState(0);
  const [suites, setSuites] = useState<WaSuite[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState("");
  const [selected, setSelected] = useState<Set<string>>(new Set());
  const [confirm, setConfirm] = useState(false);

  const setParam = (patch: Record<string, string>) => {
    const next = new URLSearchParams(params.toString());
    for (const [k, v] of Object.entries(patch)) {
      if (v) next.set(k, v);
      else next.delete(k);
    }
    if (!("page" in patch)) next.delete("page");
    router.replace(`/automation/runs${next.size ? `?${next}` : ""}`, { scroll: false });
  };

  const load = useCallback(async () => {
    try {
      const data = await listExecRuns({ status, suite_id: suite ? Number(suite) : undefined, limit: PAGE, offset: page * PAGE });
      setRuns(data.runs);
      setTotal(data.total);
      setError("");
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err));
    } finally {
      setLoading(false);
    }
  }, [status, suite, page]);
  useEffect(() => {
    load();
  }, [load]);
  useEffect(() => {
    listSuites().then(setSuites).catch(() => undefined);
  }, []);
  usePolling(load, 3000, runs.some((r) => r.status === "queued" || r.status === "running"));

  const suiteName = new Map(suites.map((s) => [s.id, s.name]));
  const finished = runs.filter((r) => r.status !== "queued" && r.status !== "running");
  const allChecked = finished.length > 0 && finished.every((r) => selected.has(r.id));

  return (
    <AutomationShell
      title={tt("wa.runs.title", "Executions", "执行记录")}
      subtitle={tt("wa.runs.subtitle", "Every run with its report: screenshots, video, trace and logs.", "每次执行及其报告：截图、录像、Trace 与日志。")}
      actions={
        <Button size="sm" variant="ghost" icon={<RefreshCw className="h-4 w-4" />} onClick={load}>
          {tt("wa.common.refresh", "Refresh", "刷新")}
        </Button>
      }
    >
      <div className="space-y-3">
        <div className="flex flex-wrap items-center gap-2">
          <Select
            aria-label={tt("wa.scripts.status", "Status", "状态")}
            className="w-36"
            value={status}
            onChange={(v) => setParam({ status: v })}
            options={[
              { value: "", label: tt("wa.scripts.allStatus", "All status", "全部状态") },
              ...["running", "queued", "passed", "failed", "error", "cancelled"].map((s) => ({
                value: s,
                label: {
                  running: tt("wa.status.running", "Running", "执行中"),
                  queued: tt("wa.status.queued", "Queued", "排队中"),
                  passed: tt("wa.status.passed", "Passed", "通过"),
                  failed: tt("wa.status.failed", "Failed", "失败"),
                  error: tt("wa.status.error", "Error", "异常"),
                  cancelled: tt("wa.status.cancelled", "Cancelled", "已取消"),
                }[s],
              })),
            ]}
          />
          <Select
            aria-label={tt("wa.nav.suites", "Suites", "测试套件")}
            className="w-44"
            value={suite}
            onChange={(v) => setParam({ suite: v })}
            options={[{ value: "", label: tt("wa.runs.allSuites", "All executions", "全部执行") }, ...suites.map((s) => ({ value: String(s.id), label: s.name }))]}
          />
          {selected.size > 0 && (
            <Button size="sm" variant="secondary" icon={<Trash2 className="h-3.5 w-3.5" />} onClick={() => setConfirm(true)}>
              {tt("wa.runs.deleteN", "Delete {{n}}", "删除 {{n}} 条", { n: selected.size })}
            </Button>
          )}
          <span className="ml-auto text-xs text-muted-foreground">{tt("wa.runs.total", "{{n}} executions", "共 {{n}} 次执行", { n: total })}</span>
        </div>
        {error && <InlineAlert tone="danger">{error}</InlineAlert>}
        {loading ? (
          <Skeleton className="h-64 rounded-xl" />
        ) : runs.length === 0 ? (
          <EmptyState
            icon={<ListChecks className="h-8 w-8" />}
            title={tt("wa.runs.empty", "No executions yet", "还没有执行记录")}
            description={tt("wa.runs.emptyDesc", "Run a script or a suite to see results here.", "执行脚本或套件后，结果会显示在这里。")}
            action={<Link href="/automation/scripts"><Button>{tt("wa.runs.goScripts", "Go to scripts", "前往脚本库")}</Button></Link>}
          />
        ) : (
          <div className="overflow-x-auto rounded-xl border border-border">
            <table className="w-full min-w-[820px] text-sm">
              <thead className="bg-muted/40 text-left text-xs text-muted-foreground">
                <tr>
                  <th className="w-9 px-3 py-2">
                    <input type="checkbox" aria-label={tt("wa.scripts.selectAll", "Select all", "全选")} checked={allChecked} onChange={() => setSelected(allChecked ? new Set() : new Set(finished.map((r) => r.id)))} />
                  </th>
                  <th className="px-2 py-2 font-medium">{tt("wa.scripts.status", "Status", "状态")}</th>
                  <th className="px-2 py-2 font-medium">{tt("wa.runs.name", "Execution", "执行")}</th>
                  <th className="px-2 py-2 font-medium">{tt("wa.runs.result", "Result", "结果")}</th>
                  <th className="px-2 py-2 font-medium">{tt("wa.runs.trigger", "Trigger", "触发")}</th>
                  <th className="px-2 py-2 text-right font-medium">{tt("wa.runs.duration", "Duration", "耗时")}</th>
                  <th className="px-2 py-2 text-right font-medium">{tt("wa.runs.started", "Started", "开始时间")}</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-border">
                {runs.map((run) => {
                  const done = run.status !== "queued" && run.status !== "running";
                  return (
                    <tr key={run.id} className={cn("hover:bg-muted/30", selected.has(run.id) && "bg-primary/5")}>
                      <td className="px-3 py-2">
                        <input
                          type="checkbox"
                          aria-label={run.id}
                          disabled={!done}
                          checked={selected.has(run.id)}
                          onChange={() =>
                            setSelected((prev) => {
                              const next = new Set(prev);
                              if (next.has(run.id)) next.delete(run.id);
                              else next.add(run.id);
                              return next;
                            })
                          }
                        />
                      </td>
                      <td className="px-2 py-2"><ExecStatusChip status={run.status} /></td>
                      <td className="max-w-[340px] px-2 py-2">
                        <Link href={`/automation/runs/${run.id}`} className="block truncate font-medium hover:text-primary">{run.title || run.id}</Link>
                        <p className="truncate text-xs text-muted-foreground">
                          {run.suite_id ? tt("wa.report.suite", "Suite: {{name}}", "套件：{{name}}", { name: suiteName.get(run.suite_id) ?? `#${run.suite_id}` }) : <span className="font-mono">{run.id}</span>}
                        </p>
                      </td>
                      <td className="whitespace-nowrap px-2 py-2 text-xs tabular-nums">
                        <span className="text-emerald-600 dark:text-emerald-400">✓{run.stats.passed ?? 0}</span>{" "}
                        <span className="text-red-600 dark:text-red-400">✗{(run.stats.failed ?? 0) + (run.stats.error ?? 0)}</span>
                        {(run.stats.flaky ?? 0) > 0 && <span className="text-amber-600"> ⚠{run.stats.flaky}</span>}
                        <span className="text-muted-foreground"> / {run.stats.total ?? 0}</span>
                      </td>
                      <td className="whitespace-nowrap px-2 py-2 text-xs text-muted-foreground">{triggerLabel(tt, run.trigger)} · {run.triggered_by}</td>
                      <td className="whitespace-nowrap px-2 py-2 text-right text-xs text-muted-foreground">{fmtDuration(runDuration(run))}</td>
                      <td className="whitespace-nowrap px-2 py-2 text-right text-xs text-muted-foreground">{fmtTime(run.created_at, lang)}</td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>
        )}
        {total > PAGE && (
          <div className="flex items-center justify-between text-xs text-muted-foreground">
            <span>{tt("wa.common.range", "{{a}}–{{b}} of {{n}}", "第 {{a}}–{{b}} 条，共 {{n}} 条", { a: page * PAGE + 1, b: Math.min(total, (page + 1) * PAGE), n: total })}</span>
            <div className="flex gap-1">
              <Button size="sm" variant="secondary" disabled={page === 0} onClick={() => setParam({ page: String(page - 1) })}>{tt("wa.common.prev", "Previous", "上一页")}</Button>
              <Button size="sm" variant="secondary" disabled={(page + 1) * PAGE >= total} onClick={() => setParam({ page: String(page + 1) })}>{tt("wa.common.next", "Next", "下一页")}</Button>
            </div>
          </div>
        )}
      </div>
      <ConfirmDialog
        open={confirm}
        tone="danger"
        title={tt("wa.runs.deleteQ", "Delete {{n}} execution(s) and their artefacts?", "删除 {{n}} 条执行记录及其产物？", { n: selected.size })}
        confirmLabel={tt("wa.common.delete", "Delete", "删除")}
        cancelLabel={tt("wa.common.cancel", "Cancel", "取消")}
        onConfirm={async () => {
          await deleteExecRuns([...selected]).catch(() => undefined);
          setSelected(new Set());
          setConfirm(false);
          load();
        }}
        onCancel={() => setConfirm(false)}
      />
    </AutomationShell>
  );
}
