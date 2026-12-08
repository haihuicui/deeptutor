"use client";

import Link from "next/link";
import {
  ArrowRight,
  BookMarked,
  CheckCircle2,
  ClipboardCheck,
  FlaskConical,
  LifeBuoy,
  ListChecks,
  Loader2,
  Sparkles,
  XCircle,
} from "lucide-react";
import { useTranslation } from "react-i18next";
import { useQuery } from "@tanstack/react-query";

import { Button, Skeleton, cn } from "@/shared/ui";
import {
  listAnalysisBatches,
  listTestcaseTasks,
  testcaseStats,
} from "@/lib/testcase-api";
import { listWikiSpaces } from "@/lib/wiki-api";
import {
  CATEGORY_ACCENT,
  PRIORITIES,
  TEST_CATEGORIES,
  type TestCategory,
  type TestcaseTask,
} from "@/lib/testcase-types";
import { taskHref } from "@/components/testcase/TestcaseTaskIndicator";

const REFRESH_MS = 30_000;

/**
 * `/dashboard` — the platform home. Answers four questions at a glance:
 * how much do I have (KPIs), where does coverage sit (category × priority),
 * what needs my review (latest analysis batch), and what is running right
 * now (task list). Every card deep-links into the surface that owns it.
 *
 * Data layer: TanStack Query (the pattern-setter for the platform) — each
 * widget refetches on a 30s interval; errors surface per-query.
 */
export default function DashboardPage() {
  const { t } = useTranslation();
  const statsQuery = useQuery({
    queryKey: ["testcase", "stats"],
    queryFn: testcaseStats,
    refetchInterval: REFRESH_MS,
  });
  const batchesQuery = useQuery({
    queryKey: ["testcase", "analysis-batches", 5],
    queryFn: () => listAnalysisBatches(5),
    refetchInterval: REFRESH_MS,
  });
  const tasksQuery = useQuery({
    queryKey: ["testcase", "tasks", 6],
    queryFn: () => listTestcaseTasks(6),
    refetchInterval: REFRESH_MS,
  });
  const spacesQuery = useQuery({
    queryKey: ["wiki", "spaces"],
    queryFn: listWikiSpaces,
    refetchInterval: REFRESH_MS,
  });

  const stats = statsQuery.data ?? null;
  const batches = batchesQuery.data ?? [];
  const tasks = tasksQuery.data?.tasks ?? [];
  const running = tasksQuery.data?.running ?? 0;
  const wikiCount = spacesQuery.data?.length ?? null;
  const loading =
    statsQuery.isPending && batchesQuery.isPending && tasksQuery.isPending;
  const error =
    statsQuery.error?.message ??
    batchesQuery.error?.message ??
    tasksQuery.error?.message ??
    "";

  const reviewBatch =
    batches.find((b) => b.status === "points_ready") ?? batches[0] ?? null;
  const reviewTotal = reviewBatch?.point_count ?? 0;
  const reviewPending = reviewBatch?.pending_count ?? 0;
  const reviewDone = Math.max(0, reviewTotal - reviewPending);
  const reviewPct =
    reviewTotal > 0 ? Math.round((reviewDone / reviewTotal) * 100) : 0;

  const priorityTotal = PRIORITIES.reduce(
    (sum, p) => sum + (stats?.by_priority[p] ?? 0),
    0,
  );
  const categoryTotal = TEST_CATEGORIES.reduce(
    (sum, c) => sum + (stats?.by_category?.[c] ?? 0),
    0,
  );

  return (
    <div className="mx-auto flex h-full w-full max-w-7xl flex-col gap-5 overflow-y-auto p-4 lg:p-6">
      <header className="flex flex-wrap items-center gap-3">
        <div className="min-w-0 flex-1">
          <h1 className="text-lg font-semibold text-foreground">
            {t("dashboard.title", { defaultValue: "Dashboard" })}
          </h1>
          <p className="text-xs text-muted-foreground">
            {t("dashboard.subtitle", {
              defaultValue: "Your testing assets, review queue and running tasks at a glance.",
            })}
          </p>
        </div>
        <Link href="/test-design">
          <Button size="sm" icon={<FlaskConical className="h-4 w-4" />}>
            {t("dashboard.newGeneration", { defaultValue: "New generation" })}
          </Button>
        </Link>
      </header>

      {error && (
        <p className="rounded-xl bg-destructive/10 px-4 py-2 text-sm text-destructive">{error}</p>
      )}

      {/* New-user onboarding: an empty library means the account has never
          generated — point them at the guide instead of a wall of zeros.
          `shrink-0` because `overflow-hidden` + a flex-column page would
          otherwise let this card collapse when content exceeds the viewport. */}
      {!loading && stats && stats.total === 0 && (
        <section className="relative shrink-0 overflow-hidden rounded-2xl border border-primary/30 bg-primary/5 p-5">
          <div className="flex flex-wrap items-center gap-4">
            <span className="flex h-10 w-10 shrink-0 items-center justify-center rounded-2xl bg-primary/10 text-primary">
              <LifeBuoy className="h-5 w-5" aria-hidden />
            </span>
            <div className="min-w-0 flex-1">
              <h2 className="text-sm font-semibold text-foreground">
                {t("dashboard.onboarding.title", {
                  defaultValue: "New here? Run your first AI test generation in 10 minutes",
                })}
              </h2>
              <p className="mt-1 text-xs leading-relaxed text-muted-foreground">
                {t("dashboard.onboarding.desc", {
                  defaultValue:
                    "The guide walks you through connecting a model provider, picking a default model, and the full requirement → test points → cases workflow.",
                })}
              </p>
              <p className="mt-1.5 inline-flex items-center gap-1.5 rounded-full border border-primary/30 bg-primary/10 px-2.5 py-0.5 text-[11px] text-primary">
                {t("dashboard.onboarding.comingSoon", {
                  defaultValue: "Coming soon: API & UI automation agents that turn approved cases into runnable scripts",
                })}
              </p>
            </div>
            <div className="flex shrink-0 flex-wrap items-center gap-2">
              <Link href="/help">
                <Button size="sm" icon={<LifeBuoy className="h-4 w-4" />}>
                  {t("dashboard.onboarding.helpCta", { defaultValue: "Open the guide" })}
                </Button>
              </Link>
              <Link
                href="/showcase"
                className="inline-flex items-center gap-1 rounded-lg px-2 py-1.5 text-xs font-medium text-primary hover:underline"
              >
                {t("dashboard.onboarding.showcaseCta", { defaultValue: "Platform highlights" })}
                <Sparkles className="h-3.5 w-3.5" aria-hidden />
              </Link>
            </div>
          </div>
        </section>
      )}

      {/* KPI cards */}
      <div className="grid grid-cols-2 gap-3 lg:grid-cols-4">
        <KpiCard
          href="/cases"
          icon={<ListChecks className="h-4 w-4" aria-hidden />}
          label={t("dashboard.kpi.cases", { defaultValue: "Test cases" })}
          value={stats?.total}
          loading={loading}
        />
        <KpiCard
          href={reviewBatch ? `/test-points?batch=${encodeURIComponent(reviewBatch.id)}` : "/test-points"}
          icon={<ClipboardCheck className="h-4 w-4" aria-hidden />}
          label={t("dashboard.kpi.pendingReview", { defaultValue: "Pending review" })}
          value={reviewBatch ? reviewPending : 0}
          loading={loading}
          tone={reviewPending > 0 ? "warning" : undefined}
        />
        <KpiCard
          href="/test-design"
          icon={<FlaskConical className="h-4 w-4" aria-hidden />}
          label={t("dashboard.kpi.running", { defaultValue: "Running tasks" })}
          value={running}
          loading={loading}
          tone={running > 0 ? "info" : undefined}
        />
        <KpiCard
          href="/wiki"
          icon={<BookMarked className="h-4 w-4" aria-hidden />}
          label={t("dashboard.kpi.wikiSpaces", { defaultValue: "Wiki spaces" })}
          value={wikiCount}
          loading={loading}
        />
      </div>

      <div className="grid gap-4 lg:grid-cols-2">
        {/* Review progress */}
        <section className="rounded-2xl border border-border bg-card p-4">
          <div className="mb-3 flex items-center justify-between gap-2">
            <h2 className="text-sm font-medium text-foreground">
              {t("dashboard.reviewProgress", { defaultValue: "Review progress" })}
            </h2>
            {reviewBatch && (
              <Link
                href={`/test-points?batch=${encodeURIComponent(reviewBatch.id)}`}
                className="flex items-center gap-1 text-xs text-primary hover:underline"
              >
                {t("dashboard.gotoReview", { defaultValue: "Open review" })}
                <ArrowRight className="h-3 w-3" aria-hidden />
              </Link>
            )}
          </div>
          {loading ? (
            <Skeleton className="h-12 w-full" />
          ) : reviewBatch ? (
            <>
              <p className="mb-2 truncate text-xs text-muted-foreground">
                {reviewBatch.objective}
              </p>
              <div
                className="h-2.5 w-full overflow-hidden rounded-full bg-muted"
                role="progressbar"
                aria-valuenow={reviewPct}
                aria-valuemin={0}
                aria-valuemax={100}
              >
                <div
                  className="h-full rounded-full bg-primary transition-[width] duration-500"
                  style={{ width: `${reviewPct}%` }}
                />
              </div>
              <p className="mt-2 text-xs text-muted-foreground tabular-nums">
                {t("dashboard.reviewSummary", {
                  defaultValue: "{{done}} / {{total}} reviewed ({{pct}}%)",
                  done: reviewDone,
                  total: reviewTotal,
                  pct: reviewPct,
                })}
                {(reviewBatch.needs_attention_count ?? 0) > 0 && (
                  <span className="ml-2 text-[var(--warning-foreground)]">
                    {t("dashboard.needsAttention", {
                      defaultValue: "{{count}} need attention",
                      count: reviewBatch.needs_attention_count ?? 0,
                    })}
                  </span>
                )}
              </p>
            </>
          ) : (
            <p className="py-4 text-center text-xs text-muted-foreground">
              {t("dashboard.noBatch", {
                defaultValue: "No analysis batch yet — start from Test Design.",
              })}
            </p>
          )}
        </section>

        {/* Running / recent tasks */}
        <section className="rounded-2xl border border-border bg-card p-4">
          <h2 className="mb-3 text-sm font-medium text-foreground">
            {t("dashboard.recentTasks", { defaultValue: "Recent tasks" })}
          </h2>
          {loading ? (
            <div className="space-y-2">
              <Skeleton className="h-8 w-full" />
              <Skeleton className="h-8 w-full" />
            </div>
          ) : tasks.length === 0 ? (
            <p className="py-4 text-center text-xs text-muted-foreground">
              {t("dashboard.noTasks", { defaultValue: "No tasks yet." })}
            </p>
          ) : (
            <ul className="space-y-1.5">
              {tasks.map((task) => (
                <li key={task.id}>
                  <Link
                    href={taskHref(task)}
                    className="flex items-center gap-2.5 rounded-xl border border-border/60 px-3 py-2 transition-colors hover:bg-muted"
                  >
                    <TaskStatusIcon status={task.status} />
                    <span className="min-w-0 flex-1 truncate text-xs text-foreground">
                      {task.objective}
                    </span>
                    <span className="shrink-0 text-[10px] text-muted-foreground">
                      {t(`dashboard.taskKind.${task.kind}`, { defaultValue: task.kind })}
                    </span>
                  </Link>
                </li>
              ))}
            </ul>
          )}
        </section>
      </div>

      {/* Distributions */}
      {stats && stats.total > 0 && (
        <div className="grid gap-4 lg:grid-cols-2">
          <section className="rounded-2xl border border-border bg-card p-4">
            <h2 className="mb-3 text-sm font-medium text-foreground">
              {t("dashboard.byCategory", { defaultValue: "Cases by category" })}
            </h2>
            <DistributionBar
              total={categoryTotal}
              segments={TEST_CATEGORIES.map((category) => ({
                key: category,
                label: t(`testcase.category.${category}`, { defaultValue: category }),
                count: stats.by_category?.[category] ?? 0,
                accent: CATEGORY_ACCENT[category as TestCategory],
              }))}
            />
          </section>
          <section className="rounded-2xl border border-border bg-card p-4">
            <h2 className="mb-3 text-sm font-medium text-foreground">
              {t("dashboard.byPriority", { defaultValue: "Cases by priority" })}
            </h2>
            <DistributionBar
              total={priorityTotal}
              segments={PRIORITIES.map((priority) => ({
                key: priority,
                label: priority,
                count: stats.by_priority[priority] ?? 0,
                accent:
                  priority === "P0"
                    ? "bg-red-600"
                    : priority === "P1"
                      ? "bg-orange-500"
                      : priority === "P2"
                        ? "bg-sky-500"
                        : "bg-muted-foreground/50",
              }))}
            />
          </section>
        </div>
      )}
    </div>
  );
}

function KpiCard({
  href,
  icon,
  label,
  value,
  loading,
  tone,
}: {
  href: string;
  icon: React.ReactNode;
  label: string;
  value: number | null | undefined;
  loading: boolean;
  tone?: "warning" | "info";
}) {
  return (
    <Link
      href={href}
      className="group rounded-2xl border border-border bg-card p-4 transition-shadow hover:shadow-md"
    >
      <div className="flex items-center gap-2 text-xs text-muted-foreground">
        <span
          className={cn(
            "flex h-6 w-6 items-center justify-center rounded-lg",
            tone === "warning"
              ? "bg-[var(--warning-surface)] text-[var(--warning-foreground)]"
              : tone === "info"
                ? "bg-[var(--info-surface)] text-[var(--info-foreground)]"
                : "bg-primary/10 text-primary",
          )}
        >
          {icon}
        </span>
        <span className="truncate">{label}</span>
      </div>
      <div className="mt-2 text-2xl font-semibold tabular-nums text-foreground">
        {loading ? <Skeleton className="h-7 w-12" /> : (value ?? 0)}
      </div>
    </Link>
  );
}

function DistributionBar({
  total,
  segments,
}: {
  total: number;
  segments: { key: string; label: string; count: number; accent: string }[];
}) {
  return (
    <>
      <div className="flex h-2.5 w-full overflow-hidden rounded-full bg-muted">
        {segments
          .filter((s) => s.count > 0)
          .map((s) => (
            <div
              key={s.key}
              className={cn("h-full", s.accent)}
              style={{ width: `${total > 0 ? (s.count / total) * 100 : 0}%` }}
              title={`${s.label}: ${s.count}`}
            />
          ))}
      </div>
      <ul className="mt-3 flex flex-wrap gap-x-4 gap-y-1.5">
        {segments.map((s) => (
          <li key={s.key} className="flex items-center gap-1.5 text-xs text-muted-foreground">
            <span aria-hidden className={cn("h-2 w-2 rounded-full", s.accent)} />
            <span>{s.label}</span>
            <span className="tabular-nums text-foreground">{s.count}</span>
          </li>
        ))}
      </ul>
    </>
  );
}

function TaskStatusIcon({ status }: { status: TestcaseTask["status"] }) {
  switch (status) {
    case "running":
    case "queued":
      return <Loader2 className="h-3.5 w-3.5 shrink-0 animate-spin text-primary" aria-hidden />;
    case "completed":
      return <CheckCircle2 className="h-3.5 w-3.5 shrink-0 text-[var(--success)]" aria-hidden />;
    case "failed":
    case "cancelled":
      return <XCircle className="h-3.5 w-3.5 shrink-0 text-destructive" aria-hidden />;
    default:
      return null;
  }
}
