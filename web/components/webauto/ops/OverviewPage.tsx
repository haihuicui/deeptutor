"use client";

/**
 * `/automation` — the automation overview (X1).
 *
 * Answers "how healthy are my automated checks?" at a glance: KPI cards, the
 * 14-day pass/fail trend, the scripts failing most, recent executions, and —
 * for a fresh workspace — a four-step getting-started checklist that walks the
 * asset model (应用 → 环境 → 脚本 → 套件 → 执行).
 */
import Link from "next/link";
import { useCallback, useEffect, useState } from "react";
import { AppWindow, ArrowRight, CheckCircle2, Circle, Compass, Layers, ListChecks, Plus, RefreshCw } from "lucide-react";

import { Button, EmptyState, InlineAlert, Skeleton } from "@/shared/ui";
import { getExecOverview, type ExecOverview } from "@/lib/webauto-ops-api";
import { useWaT } from "./i18n";
import {
  AutomationShell,
  Card,
  ExecStatusChip,
  SandboxBanner,
  StatCard,
  fmtDuration,
  fmtTime,
  runDuration,
  triggerLabel,
  usePolling,
} from "./shared";

function TrendChart({ trend }: { trend: ExecOverview["trend"] }) {
  const { tt } = useWaT();
  // Anchor the 14-day window on "today", captured once per mount.
  const [today] = useState(() => Date.now());
  // Fill the 14-day window so gaps read as "no runs" instead of collapsing.
  const days: Array<{ date: string; passed: number; failed: number; flaky: number }> = [];
  const byDate = new Map(trend.map((row) => [row.date, row]));
  for (let i = 13; i >= 0; i--) {
    const d = new Date(today - i * 86400000);
    const key = `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, "0")}-${String(d.getDate()).padStart(2, "0")}`;
    days.push(byDate.get(key) ?? { date: key, passed: 0, failed: 0, flaky: 0 });
  }
  const max = Math.max(1, ...days.map((d) => d.passed + d.failed));
  const W = 560;
  const H = 140;
  const bw = W / days.length;
  return (
    <div>
      <svg viewBox={`0 0 ${W} ${H + 18}`} className="h-44 w-full" role="img" aria-label={tt("wa.overview.trend", "Pass / fail trend", "通过 / 失败趋势")}>
        {[0.25, 0.5, 0.75, 1].map((f) => (
          <line key={f} x1={0} x2={W} y1={H - H * f} y2={H - H * f} className="stroke-border" strokeDasharray="2 4" />
        ))}
        {days.map((day, i) => {
          const ph = (day.passed / max) * (H - 4);
          const fh = (day.failed / max) * (H - 4);
          const x = i * bw + bw * 0.2;
          const w = bw * 0.6;
          return (
            <g key={day.date}>
              <title>{`${day.date}  ✓${day.passed}  ✗${day.failed}  ⚠${day.flaky}`}</title>
              <rect x={x} y={H - ph} width={w} height={ph} rx={2} className="fill-emerald-500/80" />
              <rect x={x} y={H - ph - fh} width={w} height={fh} rx={2} className="fill-red-500/80" />
              {day.flaky > 0 && <circle cx={x + w / 2} cy={H - ph - fh - 5} r={2.5} className="fill-amber-400" />}
              {i % 2 === 0 && (
                <text x={x + w / 2} y={H + 13} textAnchor="middle" className="fill-muted-foreground text-[9px]">
                  {day.date.slice(5)}
                </text>
              )}
            </g>
          );
        })}
      </svg>
      <div className="mt-1 flex gap-4 text-xs text-muted-foreground">
        <span className="flex items-center gap-1"><span className="h-2 w-2 rounded-sm bg-emerald-500" />{tt("wa.status.passed", "Passed", "通过")}</span>
        <span className="flex items-center gap-1"><span className="h-2 w-2 rounded-sm bg-red-500" />{tt("wa.status.failed", "Failed", "失败")}</span>
        <span className="flex items-center gap-1"><span className="h-2 w-2 rounded-full bg-amber-400" />{tt("wa.status.flaky", "Flaky", "不稳定")}</span>
      </div>
    </div>
  );
}

function GettingStarted({ data }: { data: ExecOverview }) {
  const { tt } = useWaT();
  const scripts = Object.values(data.scripts_by_status).reduce((a, b) => a + b, 0);
  const steps = [
    {
      done: data.apps > 0,
      icon: AppWindow,
      href: "/automation/apps",
      title: tt("wa.start.s1", "Register the app and its environments", "登记被测应用与环境"),
      desc: tt("wa.start.s1d", "Base URL per environment (test / staging / prod) plus a test account if login is required.", "为每个环境（测试 / 预发 / 生产）配置地址；需要登录时再添加测试账号。"),
    },
    {
      done: scripts > 0,
      icon: Compass,
      href: "/automation/explore",
      title: tt("wa.start.s2", "Explore and generate scripts", "AI 探索并生成脚本"),
      desc: tt("wa.start.s2d", "The agent drives a real browser through the environment and writes Playwright scripts — or add your own.", "智能体在真实浏览器中走查环境并编写 Playwright 脚本，也可手动新建。"),
    },
    {
      done: data.suites > 0,
      icon: Layers,
      href: "/automation/suites",
      title: tt("wa.start.s3", "Group scripts into a suite", "把脚本组织成测试套件"),
      desc: tt("wa.start.s3d", "Pick scripts or a tag filter, then schedule it nightly or trigger it from CI.", "按脚本或标签筛选组成套件，可设置定时执行或由 CI 触发。"),
    },
    {
      done: data.total_runs > 0,
      icon: ListChecks,
      href: "/automation/runs",
      title: tt("wa.start.s4", "Run and read the report", "执行并查看报告"),
      desc: tt("wa.start.s4d", "Every failure keeps screenshots, video and a step-by-step trace; AI repair proposes a fix.", "每次失败都保留截图、录像和逐步 Trace，并可一键 AI 修复。"),
    },
  ];
  if (steps.every((s) => s.done)) return null;
  return (
    <Card className="mb-4">
      <h2 className="mb-3 text-sm font-semibold">{tt("wa.start.title", "Get started in four steps", "四步上手")}</h2>
      <ol className="grid gap-3 md:grid-cols-2 xl:grid-cols-4">
        {steps.map((step, i) => (
          <li key={i}>
            <Link href={step.href} className="flex h-full gap-3 rounded-lg border border-border p-3 transition-colors hover:border-primary/50">
              {step.done ? <CheckCircle2 className="mt-0.5 h-5 w-5 shrink-0 text-emerald-500" /> : <Circle className="mt-0.5 h-5 w-5 shrink-0 text-muted-foreground/50" />}
              <div>
                <p className="flex items-center gap-1.5 text-sm font-medium">
                  <step.icon className="h-4 w-4 text-primary" />
                  {step.title}
                </p>
                <p className="mt-1 text-xs text-muted-foreground">{step.desc}</p>
              </div>
            </Link>
          </li>
        ))}
      </ol>
    </Card>
  );
}

export default function OverviewPage() {
  const { tt, lang } = useWaT();
  const [data, setData] = useState<ExecOverview | null>(null);
  const [error, setError] = useState("");

  const load = useCallback(async () => {
    try {
      setData(await getExecOverview(14));
      setError("");
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err));
    }
  }, []);
  useEffect(() => {
    // eslint-disable-next-line react-hooks/set-state-in-effect -- initial fetch
    load();
  }, [load]);
  usePolling(load, 5000, Boolean(data?.queue.running_items));

  const totals = (data?.trend ?? []).reduce(
    (acc, d) => ({ passed: acc.passed + d.passed, failed: acc.failed + d.failed, flaky: acc.flaky + d.flaky }),
    { passed: 0, failed: 0, flaky: 0 },
  );
  const executed = totals.passed + totals.failed;
  const passRate = executed ? Math.round((totals.passed / executed) * 100) : null;
  const byStatus = data?.scripts_by_status ?? {};
  const scriptTotal = Object.values(byStatus).reduce((a, b) => a + b, 0);

  return (
    <AutomationShell
      title={tt("wa.overview.title", "Automation overview", "自动化概览")}
      subtitle={tt(
        "wa.overview.subtitle",
        "Health of your automated web checks over the last 14 days.",
        "最近 14 天 Web 自动化用例的健康状况。",
      )}
      actions={
        <>
          <Button variant="ghost" size="sm" icon={<RefreshCw className="h-4 w-4" />} onClick={load}>
            {tt("wa.common.refresh", "Refresh", "刷新")}
          </Button>
          <Link href="/automation/explore">
            <Button size="sm" icon={<Plus className="h-4 w-4" />}>
              {tt("wa.overview.newScripts", "Generate scripts", "生成脚本")}
            </Button>
          </Link>
        </>
      }
    >
      <div className="space-y-4">
        <SandboxBanner />
        {error && <InlineAlert tone="danger">{error}</InlineAlert>}
        {!data && !error && (
          <div className="grid gap-3 md:grid-cols-4">
            {[0, 1, 2, 3].map((i) => (
              <Skeleton key={i} className="h-24 rounded-xl" />
            ))}
          </div>
        )}
        {data && (
          <>
            <GettingStarted data={data} />
            <div className="grid grid-cols-2 gap-3 md:grid-cols-3 xl:grid-cols-6">
              <StatCard
                label={tt("wa.kpi.passRate", "Pass rate (14d)", "通过率（14 天）")}
                value={passRate == null ? "—" : `${passRate}%`}
                tone={passRate == null ? undefined : passRate >= 90 ? "success" : passRate >= 70 ? "warning" : "danger"}
                hint={tt("wa.kpi.passRateHint", "{{p}} passed · {{f}} failed", "通过 {{p}} · 失败 {{f}}", { p: totals.passed, f: totals.failed })}
              />
              <StatCard
                label={tt("wa.kpi.flaky", "Flaky (14d)", "不稳定（14 天）")}
                value={totals.flaky}
                tone={totals.flaky ? "warning" : undefined}
                hint={tt("wa.kpi.flakyHint", "passed only on retry", "重试后才通过")}
              />
              <StatCard
                label={tt("wa.kpi.scripts", "Scripts", "脚本")}
                value={scriptTotal}
                href="/automation/scripts"
                hint={tt("wa.kpi.scriptsHint", "{{v}} validated · {{f}} failing", "已验证 {{v}} · 失败 {{f}}", {
                  v: byStatus.validated ?? 0,
                  f: byStatus.failed ?? 0,
                })}
              />
              <StatCard label={tt("wa.kpi.suites", "Suites", "测试套件")} value={data.suites} href="/automation/suites" />
              <StatCard label={tt("wa.kpi.apps", "Apps", "应用")} value={data.apps} href="/automation/apps" />
              <StatCard
                label={tt("wa.kpi.queue", "Running now", "正在执行")}
                value={`${data.queue.running_items}/${data.queue.max_parallel}`}
                hint={tt("wa.kpi.queueHint", "scripts / parallel slots", "脚本数 / 并发上限")}
                href="/automation/runs"
              />
            </div>

            <div className="grid gap-4 lg:grid-cols-[minmax(0,3fr)_minmax(0,2fr)]">
              <Card>
                <h2 className="mb-2 text-sm font-semibold">{tt("wa.overview.trend", "Pass / fail trend", "通过 / 失败趋势")}</h2>
                <TrendChart trend={data.trend} />
              </Card>
              <Card>
                <h2 className="mb-2 text-sm font-semibold">{tt("wa.overview.topFailing", "Failing most often", "失败最多的脚本")}</h2>
                {data.top_failing.length === 0 ? (
                  <p className="py-6 text-center text-sm text-muted-foreground">
                    {tt("wa.overview.noFailures", "No failures in the last 14 days.", "最近 14 天没有失败记录。")}
                  </p>
                ) : (
                  <ul className="divide-y divide-border">
                    {data.top_failing.map((row) => (
                      <li key={row.script_id}>
                        <Link href={`/automation/scripts/${row.script_id}`} className="flex items-center justify-between gap-2 py-2 text-sm hover:text-primary">
                          <span className="truncate">{row.title}</span>
                          <span className="shrink-0 text-xs tabular-nums text-muted-foreground">
                            <span className="text-red-600 dark:text-red-400">{row.failed}</span>/{row.total}
                            {row.flaky > 0 && <span className="ml-1.5 text-amber-600">⚠{row.flaky}</span>}
                          </span>
                        </Link>
                      </li>
                    ))}
                  </ul>
                )}
              </Card>
            </div>

            <Card>
              <div className="mb-2 flex items-center justify-between">
                <h2 className="text-sm font-semibold">{tt("wa.overview.recent", "Recent executions", "最近执行")}</h2>
                <Link href="/automation/runs" className="flex items-center gap-1 text-xs text-primary hover:underline">
                  {tt("wa.common.viewAll", "View all", "查看全部")}
                  <ArrowRight className="h-3 w-3" />
                </Link>
              </div>
              {data.recent_runs.length === 0 ? (
                <EmptyState
                  compact
                  title={tt("wa.runs.empty", "No executions yet", "还没有执行记录")}
                  description={tt("wa.runs.emptyDesc", "Run a script or a suite to see results here.", "执行脚本或套件后，结果会显示在这里。")}
                />
              ) : (
                <table className="w-full text-sm">
                  <tbody className="divide-y divide-border">
                    {data.recent_runs.map((run) => (
                      <tr key={run.id} className="hover:bg-muted/40">
                        <td className="py-2 pr-3">
                          <ExecStatusChip status={run.status} />
                        </td>
                        <td className="w-2/5 max-w-0 py-2 pr-3">
                          <Link href={`/automation/runs/${run.id}`} className="block truncate font-medium hover:text-primary">
                            {run.title || run.id}
                          </Link>
                        </td>
                        <td className="whitespace-nowrap py-2 pr-3 text-xs tabular-nums text-muted-foreground">
                          ✓{run.stats.passed ?? 0} ✗{(run.stats.failed ?? 0) + (run.stats.error ?? 0)}
                          {(run.stats.flaky ?? 0) > 0 && ` ⚠${run.stats.flaky}`} / {run.stats.total ?? 0}
                        </td>
                        <td className="hidden whitespace-nowrap py-2 pr-3 text-xs text-muted-foreground md:table-cell">
                          {triggerLabel(tt, run.trigger)} · {run.triggered_by}
                        </td>
                        <td className="whitespace-nowrap py-2 pr-3 text-right text-xs text-muted-foreground">{fmtDuration(runDuration(run))}</td>
                        <td className="whitespace-nowrap py-2 text-right text-xs text-muted-foreground">{fmtTime(run.created_at, lang)}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              )}
            </Card>
          </>
        )}
      </div>
    </AutomationShell>
  );
}
