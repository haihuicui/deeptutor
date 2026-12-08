"use client";

/**
 * `/api-automation/runs` — executions that contain API cases (API-only runs
 * and mixed web + API suites share the web-automation execution engine).
 */
import Link from "next/link";
import { useCallback, useEffect, useState } from "react";
import { PlayCircle } from "lucide-react";

import { Button, EmptyState, InlineAlert, Select, Skeleton } from "@/shared/ui";
import { listApiRuns, type ApiRun } from "@/lib/apiauto-api";
import { useWaT } from "@/components/webauto/ops/i18n";
import { triggerLabel } from "@/components/webauto/ops/shared";
import { ApiShell, ExecStatusChip, errMsg, fmtDuration, fmtTime, usePolling, useQueryParam } from "./shared";

const PAGE = 30;

export default function RunsPage() {
  const { tt, lang } = useWaT();
  const [status, setStatus] = useQueryParam("status", "");
  const [page, setPage] = useState(0);
  const [runs, setRuns] = useState<ApiRun[] | null>(null);
  const [total, setTotal] = useState(0);
  const [error, setError] = useState("");

  const load = useCallback(async () => {
    try {
      const r = await listApiRuns({ status, limit: PAGE, offset: page * PAGE });
      setRuns(r.runs);
      setTotal(r.total);
      setError("");
    } catch (err) {
      setError(errMsg(err));
    }
  }, [status, page]);
  useEffect(() => {
    // eslint-disable-next-line react-hooks/set-state-in-effect -- initial fetch
    load();
  }, [load]);
  usePolling(load, 3000, !!runs?.some((r) => r.status === "running" || r.status === "queued"));

  return (
    <ApiShell
      title={tt("aa.runs.title", "Executions", "执行记录")}
      subtitle={tt(
        "aa.runs.subtitle",
        "Every request / response, assertion and cURL is kept per step; failures are clustered and can be analysed by AI.",
        "每个步骤的请求 / 响应、断言与 cURL 均留存；失败自动聚类，可由 AI 分析根因。",
      )}
      actions={
        <Select
          value={status}
          onChange={(v) => {
            setPage(0);
            setStatus(v);
          }}
          aria-label={tt("aa.runs.fStatus", "Status", "状态")}
          options={[
            { value: "", label: tt("aa.cases.allStatus", "All statuses", "全部状态") },
            { value: "running", label: tt("aa.job.running", "Running", "进行中") },
            { value: "passed", label: tt("aa.res.passed", "Passed", "通过") },
            { value: "failed", label: tt("aa.res.failed", "Failed", "失败") },
            { value: "error", label: tt("aa.res.error", "Error", "异常") },
            { value: "cancelled", label: tt("aa.job.cancelled", "Cancelled", "已取消") },
          ]}
        />
      }
    >
      {error && <InlineAlert tone="danger">{error}</InlineAlert>}
      {!runs ? (
        <Skeleton className="h-72" />
      ) : runs.length === 0 ? (
        <EmptyState
          icon={<PlayCircle className="h-8 w-8" />}
          title={tt("aa.runs.empty", "No executions", "暂无执行记录")}
          description={tt("aa.runs.emptyDesc", "Select cases in the case library and run them, or add API cases to a web-automation suite.", "在用例库选择用例执行，或把接口用例加入 Web 自动化的测试套件。")}
          action={
            <Link href="/api-automation/cases">
              <Button>{tt("aa.nav.cases", "Cases", "用例库")}</Button>
            </Link>
          }
        />
      ) : (
        <div className="space-y-3">
          <div className="overflow-x-auto rounded-xl border border-border">
            <table className="w-full text-sm">
              <thead className="bg-muted/50 text-left text-xs text-muted-foreground">
                <tr>
                  <th className="px-3 py-2 font-normal">{tt("aa.runs.colTitle", "Execution", "执行")}</th>
                  <th className="px-3 py-2 font-normal">{tt("aa.cases.colStatus", "Status", "状态")}</th>
                  <th className="px-3 py-2 font-normal">{tt("aa.runs.colResult", "Result", "结果")}</th>
                  <th className="hidden px-3 py-2 font-normal md:table-cell">{tt("aa.runs.colEnv", "Environment", "环境")}</th>
                  <th className="hidden px-3 py-2 font-normal md:table-cell">{tt("aa.runs.colTrigger", "Trigger", "触发")}</th>
                  <th className="px-3 py-2 text-right font-normal">{tt("aa.runs.colTime", "Started", "开始时间")}</th>
                </tr>
              </thead>
              <tbody>
                {runs.map((r) => {
                  const st = r.stats;
                  const dur = r.finished_at && r.started_at ? r.finished_at - r.started_at : null;
                  return (
                    <tr key={r.id} className="border-t border-border hover:bg-muted/30">
                      <td className="max-w-[360px] px-3 py-2">
                        <Link href={`/api-automation/runs/${encodeURIComponent(r.id)}`} className="block truncate font-medium hover:underline">
                          {r.title}
                        </Link>
                        <span className="font-mono text-[11px] text-muted-foreground">{r.id}</span>
                      </td>
                      <td className="px-3 py-2">
                        <ExecStatusChip status={r.status} />
                      </td>
                      <td className="px-3 py-2 text-xs">
                        <span className="text-emerald-600">✓{st.passed ?? 0}</span>
                        <span className="ml-2 text-destructive">✗{(st.failed ?? 0) + (st.error ?? 0)}</span>
                        {(st.flaky ?? 0) > 0 && <span className="ml-2 text-amber-600">~{st.flaky}</span>}
                        <span className="ml-2 text-muted-foreground">/ {st.total ?? 0}</span>
                        {dur != null && <span className="ml-2 text-muted-foreground">{fmtDuration(dur)}</span>}
                      </td>
                      <td className="hidden px-3 py-2 text-xs text-muted-foreground md:table-cell">{r.env?.name ?? (r.env_id ? `#${r.env_id}` : "—")}</td>
                      <td className="hidden px-3 py-2 text-xs text-muted-foreground md:table-cell">
                        {triggerLabel(tt, r.trigger)} · {r.triggered_by}
                      </td>
                      <td className="px-3 py-2 text-right text-xs text-muted-foreground">{fmtTime(r.created_at, lang)}</td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>
          {total > PAGE && (
            <div className="flex items-center justify-end gap-2 text-sm">
              <span className="text-muted-foreground">
                {page * PAGE + 1}–{Math.min(total, (page + 1) * PAGE)} / {total}
              </span>
              <Button size="sm" variant="secondary" disabled={page === 0} onClick={() => setPage(page - 1)}>
                {tt("aa.prev", "Previous", "上一页")}
              </Button>
              <Button size="sm" variant="secondary" disabled={(page + 1) * PAGE >= total} onClick={() => setPage(page + 1)}>
                {tt("aa.next", "Next", "下一页")}
              </Button>
            </div>
          )}
        </div>
      )}
    </ApiShell>
  );
}
