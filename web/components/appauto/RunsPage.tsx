"use client";

/** Executions (执行记录) for mobile projects. */
import Link from "next/link";
import { useState } from "react";
import { RefreshCw } from "lucide-react";

import { Button, InlineAlert } from "@/shared/ui";
import * as api from "@/lib/appauto-api";
import { AppShell, Empty, RunStatusChip, Totals, fmtAt, fmtMs, usePolling, useLoad, useWaT, Pick } from "./shared";

type Json = api.Json;

export default function RunsPage() {
  const { tt, lang } = useWaT();
  const [status, setStatus] = useState("");
  const [project, setProject] = useState("");
  const [page, setPage] = useState(1);
  const projects = useLoad(() => api.listProjects(), []);
  const runs = useLoad(() => api.listRuns({ status, project_id: project, page, page_size: 30 }), [status, project, page]);
  const items: Json[] = runs.data?.items || [];
  usePolling(() => void runs.reload(), 5000, items.some((r) => r.status === "queued" || r.status === "running"));
  const pages = Math.max(1, Math.ceil((runs.data?.total || 0) / 30));

  return (
    <AppShell
      title={tt("ap.runs.title", "Executions", "执行记录")}
      subtitle={tt("ap.runs.subtitle", "Every run of a mobile project: on which device, which version, and what happened to each flow.", "移动端项目的每一次执行：在哪台设备上、用的哪一版、每条流程的结果。")}
      actions={
        <Button variant="ghost" size="sm" onClick={() => void runs.reload()}>
          <RefreshCw className="h-4 w-4" />
        </Button>
      }
    >
      <div className="space-y-3">
        <div className="flex flex-wrap gap-2">
          <div className="w-56">
            <Pick value={project} onChange={(v) => { setProject(v); setPage(1); }} options={[{ value: "", label: tt("ap.runs.allProjects", "All projects", "全部项目") }, ...(projects.data?.items || []).map((p: Json) => ({ value: p.id, label: p.name }))]} />
          </div>
          <div className="w-40">
            <Pick
              value={status}
              onChange={(v) => { setStatus(v); setPage(1); }}
              options={[
                { value: "", label: tt("ap.runs.allStatus", "All statuses", "全部状态") },
                { value: "running", label: tt("ap.status.running", "Running", "执行中") },
                { value: "queued", label: tt("ap.status.queued", "Queued", "排队中") },
                { value: "passed", label: tt("ap.status.passed", "Passed", "通过") },
                { value: "failed", label: tt("ap.status.failed", "Failed", "失败") },
                { value: "error", label: tt("ap.status.error", "Error", "出错") },
                { value: "canceled", label: tt("ap.status.canceled", "Canceled", "已取消") },
              ]}
            />
          </div>
        </div>
        {runs.error && <InlineAlert tone="danger">{runs.error}</InlineAlert>}
        {items.length === 0 && !runs.loading ? (
          <Empty>{tt("ap.runs.empty", "No runs yet.", "还没有执行记录。")}</Empty>
        ) : (
          <div className="overflow-x-auto rounded-xl border border-border">
            <table className="w-full text-sm">
              <thead className="bg-muted/40 text-xs text-muted-foreground">
                <tr className="text-left">
                  <th className="px-3 py-2">#</th>
                  <th className="px-3 py-2">{tt("ap.runs.project", "Project", "项目")}</th>
                  <th className="px-3 py-2">{tt("ap.runs.status", "Status", "状态")}</th>
                  <th className="px-3 py-2">{tt("ap.runs.result", "Result", "结果")}</th>
                  <th className="px-3 py-2">{tt("ap.runs.device", "Device", "设备")}</th>
                  <th className="px-3 py-2">{tt("ap.runs.trigger", "Trigger", "触发")}</th>
                  <th className="px-3 py-2">{tt("ap.runs.duration", "Duration", "耗时")}</th>
                  <th className="px-3 py-2">{tt("ap.runs.at", "When", "时间")}</th>
                </tr>
              </thead>
              <tbody>
                {items.map((r) => (
                  <tr key={r.id} className="border-t border-border hover:bg-muted/30">
                    <td className="px-3 py-2 font-mono text-xs">
                      <Link href={`/app-automation/runs/${r.id}`} className="text-primary hover:underline">
                        #{r.seq}
                      </Link>
                    </td>
                    <td className="px-3 py-2">
                      <Link href={`/app-automation/runs/${r.id}`} className="hover:text-primary">
                        {r.project_name}
                      </Link>
                      <span className="ml-1 text-xs text-muted-foreground">v{r.version_seq}</span>
                    </td>
                    <td className="px-3 py-2">
                      <RunStatusChip status={r.status} />
                    </td>
                    <td className="px-3 py-2">
                      <Totals totals={r.totals} />
                    </td>
                    <td className="px-3 py-2 text-xs">{r.device?.label || r.device?.serial || r.node_name || "—"}</td>
                    <td className="px-3 py-2 text-xs">{r.agent_name ? `${r.trigger} · ${r.agent_name}` : r.trigger}</td>
                    <td className="px-3 py-2 text-xs">{fmtMs(r.duration_ms)}</td>
                    <td className="px-3 py-2 text-xs text-muted-foreground">{fmtAt(r.created_at, lang)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
        {pages > 1 && (
          <div className="flex items-center justify-end gap-2 text-sm">
            <Button size="sm" variant="secondary" disabled={page <= 1} onClick={() => setPage(page - 1)}>
              ‹
            </Button>
            <span>
              {page} / {pages}
            </span>
            <Button size="sm" variant="secondary" disabled={page >= pages} onClick={() => setPage(page + 1)}>
              ›
            </Button>
          </div>
        )}
      </div>
    </AppShell>
  );
}
