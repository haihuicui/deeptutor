"use client";

/**
 * `/api-automation` — overview: asset & coverage numbers, case pipeline,
 * 14-day pass trend, recent executions and generation jobs, quick actions.
 */
import Link from "next/link";
import { useCallback, useEffect, useState } from "react";
import { Boxes, PlayCircle, Sparkles, Upload } from "lucide-react";

import { Button, EmptyState, InlineAlert, Skeleton, cn } from "@/shared/ui";
import { getApiOverview, listApiRuns, listGenJobs, type ApiOverview, type ApiRun, type GenJob } from "@/lib/apiauto-api";
import { useWaT } from "@/components/webauto/ops/i18n";
import { ApiShell, Card, ExecStatusChip, STRENGTH_LEVELS, StatCard, caseStatusLabel, errMsg, fmtTime, sourceLabel, strengthLabel } from "./shared";

function TrendBars({ trend }: { trend: ApiOverview["trend"] }) {
  const { tt } = useWaT();
  const max = Math.max(1, ...trend.map((d) => d.passed + d.failed + d.error));
  if (!trend.length) return <div className="py-6 text-center text-sm text-muted-foreground">{tt("aa.ov.noTrend", "No executions yet", "暂无执行数据")}</div>;
  return (
    <div className="flex h-32 items-end gap-1">
      {trend.map((d) => {
        const total = d.passed + d.failed + d.error;
        return (
          <div key={d.date} className="flex flex-1 flex-col items-center gap-1" title={`${d.date} · ✓${d.passed} ✗${d.failed + d.error}`}>
            <div className="flex w-full flex-col justify-end overflow-hidden rounded-sm" style={{ height: `${(total / max) * 100}%` }}>
              <div className="bg-red-500/70" style={{ height: total ? `${((d.failed + d.error) / total) * 100}%` : 0 }} />
              <div className="flex-1 bg-emerald-500/70" />
            </div>
            <span className="text-[10px] text-muted-foreground">{d.date.slice(5)}</span>
          </div>
        );
      })}
    </div>
  );
}

const STRENGTH_COLORS: Record<string, string> = {
  none: "bg-destructive",
  status: "bg-amber-500",
  business: "bg-sky-500",
  data: "bg-emerald-500",
  cross: "bg-emerald-700",
};

function StrengthBar({ levels }: { levels: Record<string, number> }) {
  const { tt } = useWaT();
  const total = STRENGTH_LEVELS.reduce((n, l) => n + (levels[l] ?? 0), 0);
  if (!total) return <div className="text-sm text-muted-foreground">{tt("aa.ov.noCases", "No cases yet", "还没有用例")}</div>;
  return (
    <div className="space-y-2">
      <div className="flex h-3 overflow-hidden rounded-full bg-muted">
        {STRENGTH_LEVELS.map((l) =>
          levels[l] ? <div key={l} className={STRENGTH_COLORS[l]} style={{ width: `${(100 * levels[l]) / total}%` }} title={`${strengthLabel(tt, l)} ${levels[l]}`} /> : null,
        )}
      </div>
      <div className="flex flex-wrap gap-x-4 gap-y-1 text-xs">
        {STRENGTH_LEVELS.map((l) => (
          <Link key={l} href={`/api-automation/cases?strength=${l}`} className="flex items-center gap-1.5 hover:underline">
            <span className={cn("h-2 w-2 rounded-full", STRENGTH_COLORS[l])} />
            {strengthLabel(tt, l)}
            <span className="tabular-nums text-muted-foreground">{levels[l] ?? 0}</span>
          </Link>
        ))}
      </div>
    </div>
  );
}

export default function OverviewPage() {
  const { tt, lang } = useWaT();
  const [data, setData] = useState<ApiOverview | null>(null);
  const [runs, setRuns] = useState<ApiRun[]>([]);
  const [jobs, setJobs] = useState<GenJob[]>([]);
  const [error, setError] = useState("");

  const load = useCallback(async () => {
    try {
      const [ov, r, j] = await Promise.all([getApiOverview(14), listApiRuns({ limit: 8 }), listGenJobs(5)]);
      setData(ov);
      setRuns(r.runs);
      setJobs(j);
      setError("");
    } catch (err) {
      setError(errMsg(err));
    }
  }, []);
  useEffect(() => {
    // eslint-disable-next-line react-hooks/set-state-in-effect -- initial fetch
    load();
  }, [load]);

  const ratio = data?.coverage.ratio;
  return (
    <ApiShell
      title={tt("aa.ov.title", "API automation", "接口自动化")}
      subtitle={tt(
        "aa.ov.subtitle",
        "Import API docs, generate and validate cases with rules + AI, run them anywhere and keep the suite healthy.",
        "导入接口文档，规则 + AI 生成并实跑验证用例，统一执行与报告，持续治理用例质量。",
      )}
      actions={
        <>
          <Link href="/api-automation/assets?import=1">
            <Button variant="secondary" size="sm">
              <Upload className="mr-1.5 h-4 w-4" />
              {tt("aa.ov.import", "Import API doc", "导入接口文档")}
            </Button>
          </Link>
          <Link href="/api-automation/generate">
            <Button size="sm">
              <Sparkles className="mr-1.5 h-4 w-4" />
              {tt("aa.ov.generate", "Generate cases", "智能生成用例")}
            </Button>
          </Link>
        </>
      }
    >
      {error && <InlineAlert tone="danger">{error}</InlineAlert>}
      {!data ? (
        <div className="grid gap-3 md:grid-cols-4">
          {Array.from({ length: 4 }).map((_, i) => (
            <Skeleton key={i} className="h-24" />
          ))}
        </div>
      ) : data.defs_total === 0 ? (
        <EmptyState
          icon={<Boxes className="h-8 w-8" />}
          title={tt("aa.ov.emptyTitle", "No interface assets yet", "还没有接口资产")}
          description={tt(
            "aa.ov.emptyDesc",
            "Start by importing an OpenAPI / Swagger, Postman, Apifox or YApi document, a HAR file or cURL commands.",
            "先导入 OpenAPI / Swagger、Postman、Apifox、YApi 文档，或 HAR 抓包、cURL 命令。",
          )}
          action={
            <Link href="/api-automation/assets?import=1">
              <Button>{tt("aa.ov.import", "Import API doc", "导入接口文档")}</Button>
            </Link>
          }
        />
      ) : (
        <div className="space-y-4">
          <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-4">
            <StatCard
              label={tt("aa.ov.defs", "Interfaces", "接口数")}
              value={data.defs_total}
              hint={tt("aa.ov.services", "{{n}} services", "{{n}} 个服务", { n: data.services })}
              href="/api-automation/assets"
            />
            <StatCard
              label={tt("aa.ov.coverage", "Coverage (published cases)", "覆盖率（已发布用例）")}
              value={ratio == null ? "—" : `${Math.round(ratio * 100)}%`}
              hint={tt("aa.ov.coverageHint", "{{a}}/{{b}} interfaces · {{c}} with any case", "{{a}}/{{b}} 个接口 · {{c}} 个有用例", {
                a: data.coverage.covered,
                b: data.coverage.total,
                c: data.coverage.covered_any,
              })}
              tone={ratio != null && ratio >= 0.6 ? "success" : "warning"}
              href="/api-automation/governance"
            />
            <StatCard
              label={tt("aa.ov.cases", "Cases", "用例数")}
              value={data.cases_total}
              hint={Object.entries(data.cases_by_status)
                .map(([k, v]) => `${caseStatusLabel(tt, k)} ${v}`)
                .join(" · ")}
              href="/api-automation/cases"
            />
            <StatCard
              label={tt("aa.ov.health", "Flaky / defects", "不稳定 / 缺陷草稿")}
              value={`${data.flaky} / ${data.defects}`}
              hint={tt("aa.ov.aiUsage", "AI: {{j}} jobs · {{t}} tokens (14d)", "AI：{{j}} 次生成 · {{t}} token（14 天）", {
                j: data.ai.jobs,
                t: data.ai.tokens.toLocaleString(),
              })}
              tone={data.flaky || data.defects ? "warning" : undefined}
              href="/api-automation/governance"
            />
          </div>

          <div className="grid gap-4 lg:grid-cols-3">
            <Card className="lg:col-span-2">
              <div className="mb-3 flex items-center justify-between">
                <h2 className="text-sm font-semibold">{tt("aa.ov.trend", "Pass trend (14 days)", "通过趋势（14 天）")}</h2>
                <span className="text-xs text-muted-foreground">
                  {Object.entries(data.cases_by_source)
                    .map(([k, v]) => `${sourceLabel(tt, k)} ${v}`)
                    .join(" · ")}
                </span>
              </div>
              <TrendBars trend={data.trend} />
            </Card>
            <Card>
              <div className="mb-2 flex items-center justify-between">
                <h2 className="text-sm font-semibold">{tt("aa.ov.jobs", "Generation jobs", "生成任务")}</h2>
                <Link href="/api-automation/generate" className="text-xs text-primary hover:underline">
                  {tt("aa.viewAll", "View all", "查看全部")}
                </Link>
              </div>
              {jobs.length === 0 ? (
                <div className="py-4 text-sm text-muted-foreground">{tt("aa.ov.noJobs", "No generation yet", "还没有生成任务")}</div>
              ) : (
                <ul className="space-y-2">
                  {jobs.map((j) => (
                    <li key={j.id}>
                      <Link href={`/api-automation/generate?job=${j.id}`} className="block rounded-lg border border-border px-3 py-2 hover:border-primary/40">
                        <div className="flex items-center justify-between text-xs">
                          <span className="font-mono">{j.id}</span>
                          <span className="text-muted-foreground">{fmtTime(j.created_at, lang)}</span>
                        </div>
                        <div className="mt-1 text-xs text-muted-foreground">
                          {tt("aa.ov.jobLine", "{{n}} cases · ✓{{p}} · defects {{d}} · {{t}} tokens", "{{n}} 条 · 通过 {{p}} · 缺陷 {{d}} · {{t}} token", {
                            n: j.case_ids.length,
                            p: (j.stats.passed ?? 0) + (j.stats.repaired ?? 0),
                            d: j.stats.defect ?? 0,
                            t: j.tokens_used,
                          })}
                        </div>
                      </Link>
                    </li>
                  ))}
                </ul>
              )}
            </Card>
          </div>

          {data.strength && (
            <Card>
              <div className="mb-2 flex flex-wrap items-center gap-2">
                <h2 className="text-sm font-semibold">{tt("aa.ov.strength", "Assertion strength", "断言强度分布")}</h2>
                <span className="text-xs text-muted-foreground">
                  {tt("aa.ov.strengthHint", "A case below “business code” can pass while the business fails.", "低于「业务码」的用例在业务失败时也可能通过。")}
                </span>
                {data.strength.weak_core > 0 && (
                  <Link href="/api-automation/cases?strength=weak" className="ml-auto text-xs text-destructive hover:underline">
                    {tt("aa.ov.weakCore", "{{n}} core ({{p}}) cases with weak assertions", "{{n}} 个核心（{{p}}）用例断言偏弱", {
                      n: data.strength.weak_core,
                      p: data.strength.gate_priorities.join("/"),
                    })}
                  </Link>
                )}
                {(data.strength.pending_cases ?? 0) > 0 && (
                  <Link
                    href="/api-automation/cases?strength=pending"
                    className={cn("text-xs text-amber-700 hover:underline dark:text-amber-400", data.strength.weak_core > 0 ? "" : "ml-auto")}
                  >
                    {tt("aa.ov.pendingCases", "{{n}} cases have expectations pending review", "{{n}} 个用例有待确认的期望", { n: data.strength.pending_cases ?? 0 })}
                  </Link>
                )}
              </div>
              <StrengthBar levels={data.strength.levels} />
            </Card>
          )}

          <Card>
            <div className="mb-2 flex items-center justify-between">
              <h2 className="text-sm font-semibold">{tt("aa.ov.recentRuns", "Recent executions", "最近执行")}</h2>
              <Link href="/api-automation/runs" className="text-xs text-primary hover:underline">
                {tt("aa.viewAll", "View all", "查看全部")}
              </Link>
            </div>
            {runs.length === 0 ? (
              <div className="flex items-center gap-2 py-4 text-sm text-muted-foreground">
                <PlayCircle className="h-4 w-4" />
                {tt("aa.ov.noRuns", "No executions yet — run cases from the case library.", "还没有执行记录 —— 在用例库中选择用例执行。")}
              </div>
            ) : (
              <table className="w-full text-sm">
                <tbody>
                  {runs.map((r) => (
                    <tr key={r.id} className="border-t border-border first:border-0">
                      <td className="py-2">
                        <Link href={`/api-automation/runs/${encodeURIComponent(r.id)}`} className="hover:underline">
                          {r.title}
                        </Link>
                      </td>
                      <td className="py-2">
                        <ExecStatusChip status={r.status} />
                      </td>
                      <td className="py-2 text-xs text-muted-foreground">
                        {r.stats.passed ?? 0}/{r.stats.total ?? 0}
                      </td>
                      <td className="py-2 text-right text-xs text-muted-foreground">{fmtTime(r.created_at, lang)}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            )}
          </Card>
        </div>
      )}
    </ApiShell>
  );
}
