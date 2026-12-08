"use client";

import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import Link from "next/link";
import { useSearchParams } from "next/navigation";
import {
  AlertTriangle,
  ClipboardCheck,
  FlaskConical,
  Globe,
  GraduationCap,
  ListChecks,
  Loader2,
  Plus,
  RefreshCw,
  Search,
  Trash2,
} from "lucide-react";
import { useTranslation } from "react-i18next";

import { Button, cn, ConfirmDialog, Dialog, EmptyState, FILTER_INPUT_CLASS, IconButton, InlineAlert, Select } from "@/shared/ui";
import {
  clearPoints,
  deleteAnalysisBatch,
  deletePoints,
  deleteScenario,
  movePoints,
  getAnalysisBatch,
  listAnalysisBatches,
  listPoints,
  reviewPoints,
  type AnalysisBatchDetail,
} from "@/lib/testcase-api";
import {
  TEST_CATEGORIES,
  type AnalysisBatch,
  type CoverageMatrix,
  type TestPoint,
  type TestScenario,
} from "@/lib/testcase-types";
import { GENERATABLE } from "./test-points/utils";
import { ScenarioNode } from "./test-points/ScenarioNode";
import { PointCard } from "./test-points/PointCard";
import { CoverageTable } from "./test-points/CoverageTable";
import { PointAddDialog, PointEditDialog } from "./test-points/PointDialogs";
import { GenerateDialog } from "./test-points/GenerateDialog";
import { ExpertReviewDialog } from "./test-points/ExpertReviewDialog";

/**
 * `/test-points` — the test-point review workbench.
 *
 * Left: analysis batch picker + scenario tree. Right: the extracted test
 * points (attention-first), each with its server-verified source quotes and
 * approve / reject / edit actions. Bottom: the scenario × category coverage
 * matrix. Approved selections feed case generation directly from this page.
 *
 * Structure: this file holds only the main page component (data loading,
 * selection/review/move/delete orchestration, and page layout). The building
 * blocks live under `components/testcase/test-points/`:
 * - `ScenarioNode.tsx`   — scenario tree node (left sidebar row)
 * - `PointCard.tsx`      — single test-point card (+ quoteTone / reviewTone)
 * - `CoverageTable.tsx`  — scenario × category coverage matrix
 * - `PointDialogs.tsx`   — PointFormFields + PointEditDialog + PointAddDialog
 * - `GenerateDialog.tsx` — generate-cases-from-points dialog
 * - `utils.ts`           — shared constants (GENERATABLE)
 */
export default function TestPointsPage() {
  const { t } = useTranslation();
  const searchParams = useSearchParams();
  // Deep-link target from the case library ("所属测试点" links):
  // /test-points?batch=<id>&point=<id> focuses that exact point.
  const focusPointId = useMemo(() => {
    const raw = searchParams.get("point");
    const id = raw ? Number(raw) : NaN;
    return Number.isFinite(id) && id > 0 ? id : null;
  }, [searchParams]);
  const [batches, setBatches] = useState<AnalysisBatch[]>([]);
  const [batchId, setBatchId] = useState("");
  const [detail, setDetail] = useState<AnalysisBatchDetail | null>(null);
  const [points, setPoints] = useState<TestPoint[]>([]);
  const [total, setTotal] = useState(0);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState("");

  const [scenarioFilter, setScenarioFilter] = useState<number | null>(null);
  const [categoryFilter, setCategoryFilter] = useState("");
  const [statusFilter, setStatusFilter] = useState("");
  const [attentionOnly, setAttentionOnly] = useState(false);
  const [reasonFilter, setReasonFilter] = useState("");
  const [query, setQuery] = useState("");
  const [renderLimit, setRenderLimit] = useState(100);
  const [moveTarget, setMoveTarget] = useState<string>("");
  const [selected, setSelected] = useState<Set<number>>(new Set());

  const [editing, setEditing] = useState<TestPoint | null>(null);
  const [adding, setAdding] = useState(false);
  const [generating, setGenerating] = useState(false);
  const [expertReviewOpen, setExpertReviewOpen] = useState(false);
  // "" = all; a verdict value; "none" = no expert opinion yet; "disagrees" =
  // the expert verdict contradicts the current human status.
  const [expertFilter, setExpertFilter] = useState("");
  const [confirmingClear, setConfirmingClear] = useState(false);
  const [clearing, setClearing] = useState(false);
  const [deletingScenario, setDeletingScenario] = useState<TestScenario | null>(null);
  const [confirmingBatchDelete, setConfirmingBatchDelete] = useState(false);
  const [batchDeleteBusy, setBatchDeleteBusy] = useState(false);
  const [pendingDeleteIds, setPendingDeleteIds] = useState<number[] | null>(null);
  const [deleteBusy, setDeleteBusy] = useState(false);
  const [coverageCollapsed, setCoverageCollapsed] = useState(false);

  // ---------- data loading ----------
  useEffect(() => {
    void (async () => {
      try {
        const list = await listAnalysisBatches(30);
        setBatches(list);
        const fromUrl = searchParams.get("batch");
        const initial =
          (fromUrl && list.find((b) => b.id === fromUrl)?.id) ||
          list.find((b) => b.status === "points_ready")?.id ||
          list[0]?.id ||
          "";
        setBatchId(initial);
      } catch (err) {
        setError(err instanceof Error ? err.message : String(err));
        setLoading(false);
      }
    })();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  const load = useCallback(async () => {
    if (!batchId) {
      setLoading(false);
      return;
    }
    setLoading(true);
    setError("");
    try {
      const batchDetail = await getAnalysisBatch(batchId);
      // Page through the full point list — the endpoint caps one response at
      // 1000 rows, and a hard `limit` here used to hide every point past it.
      const baseParams = {
        batch_id: batchId,
        review_status: statusFilter,
        test_category: categoryFilter,
        needs_attention: attentionOnly,
        attention_reason: reasonFilter,
        scenario_id: scenarioFilter ?? undefined,
        q: query,
        expert_verdict:
          expertFilter && expertFilter !== "disagrees" ? expertFilter : "",
        expert_disagrees: expertFilter === "disagrees",
      };
      const POINT_PAGE = 500;
      const first = await listPoints({ ...baseParams, limit: POINT_PAGE, offset: 0 });
      let allPoints = first.points;
      while (allPoints.length < first.total) {
        const more = await listPoints({
          ...baseParams,
          limit: POINT_PAGE,
          offset: allPoints.length,
        });
        if (more.points.length === 0) break;
        allPoints = allPoints.concat(more.points);
      }
      setDetail(batchDetail);
      setPoints(allPoints);
      setTotal(first.total);
      setSelected(new Set());
      setRenderLimit(100);
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err));
    } finally {
      setLoading(false);
    }
  }, [batchId, statusFilter, categoryFilter, attentionOnly, reasonFilter, scenarioFilter, query, expertFilter]);

  useEffect(() => {
    const timer = setTimeout(() => void load(), 200);
    return () => clearTimeout(timer);
  }, [load]);

  // Deep-link focus: scroll the anchored point into view once it renders.
  const focusScrolledRef = useRef<number | null>(null);
  useEffect(() => {
    if (focusPointId == null || loading) return;
    if (!points.some((p) => p.id === focusPointId)) return;
    if (focusScrolledRef.current === focusPointId) return;
    focusScrolledRef.current = focusPointId;
    const el = document.getElementById(`testpoint-${focusPointId}`);
    el?.scrollIntoView({ behavior: "smooth", block: "center" });
  }, [focusPointId, points, loading]);

  // ---------- derived ----------
  const scenarios = useMemo(() => detail?.scenarios ?? [], [detail]);
  const coverage: CoverageMatrix | null = detail?.coverage ?? null;
  const scenarioById = useMemo(
    () => new Map(scenarios.map((s) => [s.id, s])),
    [scenarios],
  );
  const pointsByScenario = useMemo(() => {
    const groups = new Map<string, TestPoint[]>();
    for (const point of points) {
      const key = point.scenario_id != null ? String(point.scenario_id) : "none";
      const list = groups.get(key) ?? [];
      list.push(point);
      groups.set(key, list);
    }
    return groups;
  }, [points]);
  // Counts come from the batch detail (full-batch GROUP BY), never from the
  // filtered list — a scenario filter would zero every other row otherwise.
  const scenarioCounts = useMemo(() => {
    const counts = new Map<string, number>();
    const fromBatch = detail?.batch?.scenario_counts;
    if (fromBatch && typeof fromBatch === "object") {
      for (const [key, n] of Object.entries(fromBatch)) {
        counts.set(key, typeof n === "number" ? n : 0);
      }
      return counts;
    }
    for (const point of points) {
      const key = point.scenario_id != null ? String(point.scenario_id) : "none";
      counts.set(key, (counts.get(key) ?? 0) + 1);
    }
    return counts;
  }, [detail, points]);

  const approvedSelected = useMemo(
    () =>
      points.filter((p) => selected.has(p.id) && GENERATABLE.has(p.review_status)),
    [points, selected],
  );
  const batch = detail?.batch ?? null;
  const reviewCounts = batch?.review_counts ?? {};
  const reviewedCount = Math.max(
    0,
    (batch?.point_count ?? total) - (batch?.pending_count ?? 0),
  );
  const reviewTotal = batch?.point_count ?? total;
  const reviewPct = reviewTotal > 0 ? Math.round((reviewedCount / reviewTotal) * 100) : 0;

  // ---------- keyboard-driven review ----------
  // Cursor over the visible cards in their on-screen order (scenario groups,
  // render window applied). j/k move, a approve, r reject, x select, e edit.
  const [cursorId, setCursorId] = useState<number | null>(null);
  const flatVisibleIds = useMemo(
    () =>
      [...pointsByScenario.values()]
        .flat()
        .slice(0, renderLimit)
        .map((p) => p.id),
    [pointsByScenario, renderLimit],
  );

  // ---------- actions ----------
  const toggleSelect = useCallback((id: number) => {
    setSelected((prev) => {
      const next = new Set(prev);
      if (next.has(id)) next.delete(id);
      else next.add(id);
      return next;
    });
  }, []);

  const handleReview = useCallback(
    async (ids: number[], action: "approve" | "reject") => {
      // Optimistic: flip the cards immediately, reconcile on failure.
      const target = action === "approve" ? "approved" : "rejected";
      setPoints((prev) =>
        prev.map((p) => (ids.includes(p.id) ? { ...p, review_status: target } : p)),
      );
      setSelected(new Set());
      try {
        await reviewPoints(ids, action);
      } catch (err) {
        setError(err instanceof Error ? err.message : String(err));
        await load();
      }
    },
    [load],
  );

  // Keyboard "s" / per-card button: accept the expert suggestion. Advisory
  // only — this calls the same human review path as a manual approve/reject.
  const acceptExpertSuggestion = useCallback(
    (point: TestPoint) => {
      const verdict = point.ai_review?.verdict;
      if (verdict === "approve") void handleReview([point.id], "approve");
      else if (verdict === "reject") void handleReview([point.id], "reject");
    },
    [handleReview],
  );

  const handleMove = useCallback(
    async (ids: number[], scenarioId: number | null) => {
      setPoints((prev) =>
        prev.map((p) => (ids.includes(p.id) ? { ...p, scenario_id: scenarioId } : p)),
      );
      setSelected(new Set());
      try {
        await movePoints(ids, scenarioId);
        await load(); // scenario counts + groups change with the move
      } catch (err) {
        setError(err instanceof Error ? err.message : String(err));
        await load();
      }
    },
    [load],
  );

  const handleDelete = useCallback((ids: number[]) => {
    // Deletion is destructive — the caller only stages it; the actual call
    // happens after the ConfirmDialog resolves.
    setPendingDeleteIds(ids);
  }, []);

  const confirmDelete = useCallback(async () => {
    if (!pendingDeleteIds || pendingDeleteIds.length === 0) return;
    setDeleteBusy(true);
    try {
      await deletePoints(pendingDeleteIds);
      setPendingDeleteIds(null);
      await load();
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err));
    } finally {
      setDeleteBusy(false);
    }
  }, [pendingDeleteIds, load]);

  // Keep the cursor's card on screen.
  useEffect(() => {
    if (cursorId == null) return;
    document
      .getElementById(`testpoint-${cursorId}`)
      ?.scrollIntoView({ behavior: "smooth", block: "nearest" });
  }, [cursorId]);

  useEffect(() => {
    const onKeyDown = (event: KeyboardEvent) => {
      if (event.defaultPrevented || event.metaKey || event.ctrlKey || event.altKey) return;
      // Typing anywhere (inputs, dialogs) owns the keyboard.
      const target = event.target as HTMLElement | null;
      if (
        target?.closest('input, textarea, select, [contenteditable="true"], [role="dialog"], [role="alertdialog"]')
      ) {
        return;
      }
      if (flatVisibleIds.length === 0) return;
      const index = cursorId != null ? flatVisibleIds.indexOf(cursorId) : -1;
      const moveCursor = (delta: number) => {
        const next =
          index < 0
            ? delta > 0
              ? 0
              : flatVisibleIds.length - 1
            : Math.min(Math.max(index + delta, 0), flatVisibleIds.length - 1);
        setCursorId(flatVisibleIds[next]);
      };
      switch (event.key) {
        case "j":
        case "ArrowDown":
          event.preventDefault();
          moveCursor(1);
          break;
        case "k":
        case "ArrowUp":
          event.preventDefault();
          moveCursor(-1);
          break;
        case "a":
          if (cursorId != null) void handleReview([cursorId], "approve");
          break;
        case "r":
          if (cursorId != null) void handleReview([cursorId], "reject");
          break;
        case "x":
          if (cursorId != null) toggleSelect(cursorId);
          break;
        case "s": {
          if (cursorId == null) break;
          const point = points.find((p) => p.id === cursorId);
          if (point) acceptExpertSuggestion(point);
          break;
        }
        case "e": {
          if (cursorId == null) break;
          const point = points.find((p) => p.id === cursorId);
          if (point) setEditing(point);
          break;
        }
        case "Escape":
          setCursorId(null);
          break;
        default:
          break;
      }
    };
    document.addEventListener("keydown", onKeyDown);
    return () => document.removeEventListener("keydown", onKeyDown);
  }, [flatVisibleIds, cursorId, points, handleReview, toggleSelect, acceptExpertSuggestion]);

  const handleClearAll = useCallback(async () => {
    if (!batchId) return;
    setClearing(true);
    try {
      await clearPoints(batchId);
      setConfirmingClear(false);
      await load();
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err));
    } finally {
      setClearing(false);
    }
  }, [batchId, load]);

  const handleDeleteScenario = useCallback(async () => {
    if (!deletingScenario) return;
    try {
      await deleteScenario(deletingScenario.id);
      setScenarioFilter((cur) => (cur === deletingScenario.id ? null : cur));
      setDeletingScenario(null);
      await load();
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err));
    }
  }, [deletingScenario, load]);

  // Delete the whole analysis batch (points + scenarios go with it; the
  // generated cases are kept server-side), then fall back to the next
  // available batch so the picker never points at a dead id.
  const handleDeleteBatch = useCallback(async () => {
    if (!batchId) return;
    setBatchDeleteBusy(true);
    try {
      await deleteAnalysisBatch(batchId);
      const remaining = batches.filter((b) => b.id !== batchId);
      setBatches(remaining);
      setConfirmingBatchDelete(false);
      setDetail(null);
      setPoints([]);
      setTotal(0);
      const next =
        remaining.find((b) => b.status === "points_ready")?.id ||
        remaining[0]?.id ||
        "";
      setBatchId(next);
      if (!next) setLoading(false);
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err));
    } finally {
      setBatchDeleteBusy(false);
    }
  }, [batchId, batches]);

  const approveAllVisible = useCallback(() => {
    const ids = points.filter((p) => p.review_status === "pending").map((p) => p.id);
    if (ids.length) void handleReview(ids, "approve");
  }, [points, handleReview]);

  // Approve only pending points whose quotes the server verified — the
  // high-confidence fast lane that skips quote-by-quote checking.
  const verifiedPendingCount = useMemo(
    () =>
      points.filter(
        (p) => p.review_status === "pending" && p.quote_status === "verified",
      ).length,
    [points],
  );
  const approveVerifiedPending = useCallback(() => {
    const ids = points
      .filter((p) => p.review_status === "pending" && p.quote_status === "verified")
      .map((p) => p.id);
    if (ids.length) void handleReview(ids, "approve");
  }, [points, handleReview]);

  // The expert fast lane: approve every still-pending point the expert
  // endorsed. Advisory only — the click IS the human decision.
  const expertAgreedIds = useMemo(
    () =>
      points
        .filter(
          (p) => p.review_status === "pending" && p.ai_review?.verdict === "approve",
        )
        .map((p) => p.id),
    [points],
  );
  const approveExpertAgreed = useCallback(() => {
    if (expertAgreedIds.length) void handleReview(expertAgreedIds, "approve");
  }, [expertAgreedIds, handleReview]);

  // ---------- render ----------
  return (
    <div className="mx-auto flex h-full w-full max-w-7xl flex-col gap-4 overflow-hidden p-4 lg:p-6">
      <header className="flex flex-wrap items-center gap-3">
        <span className="flex h-10 w-10 items-center justify-center rounded-xl bg-primary/10 text-primary">
          <ClipboardCheck className="h-5 w-5" aria-hidden />
        </span>
        <div className="min-w-0 flex-1">
          <h1 className="text-lg font-semibold text-foreground">
            {t("testpoint.title", { defaultValue: "Test Point Review" })}
          </h1>
          <p className="text-xs text-muted-foreground">
            {batch
              ? t("testpoint.summary", {
                  defaultValue: "{{total}} points · {{pending}} pending · {{attention}} need attention",
                  total: batch.point_count ?? total,
                  pending: batch.pending_count ?? 0,
                  attention: batch.needs_attention_count ?? 0,
                })
              : t("testpoint.subtitle", {
                  defaultValue: "Review the AI-extracted test points; approved points can generate cases.",
                })}
          </p>
          {batch && reviewTotal > 0 && (
            <div
              className="mt-1.5 flex max-w-md items-center gap-2"
              role="progressbar"
              aria-valuenow={reviewPct}
              aria-valuemin={0}
              aria-valuemax={100}
            >
              <div className="h-1.5 flex-1 overflow-hidden rounded-full bg-muted">
                <div
                  className="h-full rounded-full bg-success transition-all"
                  style={{ width: `${reviewPct}%` }}
                />
              </div>
              <span className="text-[11px] text-muted-foreground">
                {t("testpoint.reviewProgress", {
                  defaultValue: "Reviewed {{done}}/{{total}} ({{pct}}%)",
                  done: reviewedCount,
                  total: reviewTotal,
                  pct: reviewPct,
                })}
              </span>
            </div>
          )}
        </div>
        <div className="flex items-center gap-2">
          <Button
            size="sm"
            variant="secondary"
            icon={<GraduationCap className="h-4 w-4" />}
            disabled={!batchId || (batch?.pending_count ?? 0) === 0}
            title={t("testpoint.expert.askHint", {
              defaultValue: "Let a Partner leave advisory verdicts on the pending points",
            })}
            onClick={() => setExpertReviewOpen(true)}
          >
            {t("testpoint.expert.ask", { defaultValue: "Ask a Partner to review" })}
          </Button>
          <Link href="/test-design">
            <Button size="sm" variant="secondary" icon={<FlaskConical className="h-4 w-4" />}>
              {t("testpoint.newAnalysis", { defaultValue: "New analysis" })}
            </Button>
          </Link>
          <Link href="/cases">
            <Button size="sm" variant="secondary" icon={<ListChecks className="h-4 w-4" />}>
              {t("testcase.libraryTitle", { defaultValue: "Case Library" })}
            </Button>
          </Link>
        </div>
      </header>

      {/* Batch picker + stale banner */}
      <div className="flex flex-wrap items-center gap-2">
        <Select
          aria-label={t("testpoint.batchPicker", { defaultValue: "Analysis batch" })}
          className="min-w-64"
          value={batchId || "__none__"}
          onChange={(v) => setBatchId(v === "__none__" ? "" : v)}
          placeholder="—"
          options={[
            ...(batches.length === 0 ? [{ value: "__none__", label: "—" }] : []),
            ...batches.map((b) => ({
              value: b.id,
              label: `${b.objective.slice(0, 40) || b.id} · ${b.point_count ?? 0} ${t("testpoint.pointsUnit", { defaultValue: "pts" })} (${t(`testpoint.batchStatus.${b.status}`, { defaultValue: b.status })})`,
            })),
          ]}
        />
        {batchId && (
          <IconButton
            size="sm"
            label={t("testpoint.deleteBatch", { defaultValue: "Delete this analysis batch" })}
            icon={<Trash2 className="h-4 w-4" />}
            disabled={batches.find((b) => b.id === batchId)?.status === "running"}
            onClick={() => setConfirmingBatchDelete(true)}
          />
        )}
        {(batch?.stale_count ?? 0) > 0 && (
          <InlineAlert tone="warning" className="py-1.5">
            {t("testpoint.staleBanner", {
              defaultValue: "{{count}} test points no longer match their source quotes due to requirement changes — please review.",
              count: batch?.stale_count ?? 0,
            })}
          </InlineAlert>
        )}
      </div>

      {!batchId && !loading ? (
        <EmptyState
          icon={<ClipboardCheck className="h-8 w-8" aria-hidden />}
          title={t("testpoint.emptyTitle", { defaultValue: "No test points yet" })}
          description={t("testpoint.emptyHint", {
            defaultValue: "Go to the Test Design Workbench and run an analysis with \"Extract test points for my review first\".",
          })}
        />
      ) : (
        <div className="grid min-h-0 flex-1 gap-4 lg:grid-cols-[minmax(220px,280px)_1fr]">
          {/* Left: scenario tree */}
          <aside className="min-h-0 overflow-y-auto rounded-2xl border border-border bg-card p-3">
            <button
              type="button"
              onClick={() => setScenarioFilter(null)}
              className={cn(
                "mb-1 flex w-full items-center justify-between rounded-xl px-3 py-2 text-sm transition-colors",
                scenarioFilter === null
                  ? "bg-primary/10 font-medium text-primary"
                  : "text-foreground hover:bg-muted",
              )}
            >
              {t("testpoint.allPoints", { defaultValue: "All test points" })}
              <span className="text-xs text-muted-foreground">{total}</span>
            </button>
            {scenarios.map((scenario) => (
              <ScenarioNode
                key={scenario.id}
                scenario={scenario}
                count={scenarioCounts.get(String(scenario.id)) ?? 0}
                active={scenarioFilter === scenario.id}
                onClick={() =>
                  setScenarioFilter((cur) => (cur === scenario.id ? null : scenario.id))
                }
                onDelete={setDeletingScenario}
              />
            ))}
            {(scenarioCounts.get("none") ?? 0) > 0 && (
              <button
                type="button"
                onClick={() => setScenarioFilter(-1)}
                className={cn(
                  "flex w-full items-center justify-between rounded-xl px-3 py-2 text-sm transition-colors",
                  scenarioFilter === -1
                    ? "bg-primary/10 font-medium text-primary"
                    : "text-foreground hover:bg-muted",
                )}
              >
                {t("testpoint.unscoped", { defaultValue: "Cross-scenario / General" })}
                <span className="text-xs text-muted-foreground">
                  {scenarioCounts.get("none")}
                </span>
              </button>
            )}
          </aside>

          {/* Right: filters + point list + coverage */}
          <section className="flex min-h-0 flex-col gap-3 overflow-hidden">
            <div className="flex flex-wrap items-center gap-2">
              <div className="relative">
                <Search
                  className="pointer-events-none absolute left-3 top-1/2 h-4 w-4 -translate-y-1/2 text-muted-foreground"
                  aria-hidden
                />
                <input
                  className={cn(FILTER_INPUT_CLASS, "pl-9")}
                  placeholder={t("testpoint.searchPlaceholder", {
                    defaultValue: "Search test points…",
                  })}
                  value={query}
                  onChange={(e) => setQuery(e.target.value)}
                />
              </div>
              <Select
                aria-label={t("testpoint.allCategories", { defaultValue: "All categories" })}
                value={categoryFilter || "__all__"}
                onChange={(v) => setCategoryFilter(v === "__all__" ? "" : v)}
                placeholder={t("testpoint.allCategories", { defaultValue: "All categories" })}
                options={[
                  { value: "__all__", label: t("testpoint.allCategories", { defaultValue: "All categories" }) },
                  ...TEST_CATEGORIES.map((category) => ({
                    value: category,
                    label: t(`testcase.category.${category}`, { defaultValue: category }),
                  })),
                ]}
              />
              <Select
                aria-label={t("testpoint.allStatuses", { defaultValue: "All statuses" })}
                value={statusFilter || "__all__"}
                onChange={(v) => setStatusFilter(v === "__all__" ? "" : v)}
                placeholder={t("testpoint.allStatuses", { defaultValue: "All statuses" })}
                options={[
                  { value: "__all__", label: t("testpoint.allStatuses", { defaultValue: "All statuses" }) },
                  ...["pending", "approved", "edited", "rejected", "added_manual", "auto_approved"].map(
                    (status) => ({
                      value: status,
                      label: t(`testpoint.review.${status}`, { defaultValue: status }),
                    }),
                  ),
                ]}
              />
              <button
                type="button"
                onClick={() => setAttentionOnly((v) => !v)}
                className={cn(
                  "inline-flex items-center gap-1.5 rounded-xl border px-3 py-2 text-xs font-medium transition-colors",
                  attentionOnly
                    ? "border-warning bg-warning/10 text-warning-foreground"
                    : "border-border bg-background text-muted-foreground hover:bg-muted",
                )}
              >
                <AlertTriangle className="h-3.5 w-3.5" aria-hidden />
                {t("testpoint.attentionOnly", { defaultValue: "Needs attention only" })}
              </button>
              <Select
                aria-label={t("testpoint.expert.filterAll", { defaultValue: "Any expert verdict" })}
                value={expertFilter || "__all__"}
                onChange={(v) => setExpertFilter(v === "__all__" ? "" : v)}
                placeholder={t("testpoint.expert.filterAll", { defaultValue: "Any expert verdict" })}
                options={[
                  { value: "__all__", label: t("testpoint.expert.filterAll", { defaultValue: "Any expert verdict" }) },
                  { value: "approve", label: t("testpoint.expert.verdictApprove", { defaultValue: "Expert: approve" }) },
                  { value: "reject", label: t("testpoint.expert.verdictReject", { defaultValue: "Expert: reject" }) },
                  { value: "uncertain", label: t("testpoint.expert.verdictUncertain", { defaultValue: "Expert: uncertain" }) },
                  { value: "none", label: t("testpoint.expert.verdictNone", { defaultValue: "No expert opinion" }) },
                  { value: "disagrees", label: t("testpoint.expert.verdictDisagrees", { defaultValue: "Expert disagrees with you" }) },
                ]}
              />
              <Select
                aria-label={t("testpoint.allReasons", { defaultValue: "All reasons" })}
                value={reasonFilter || "__all__"}
                onChange={(v) => setReasonFilter(v === "__all__" ? "" : v)}
                placeholder={t("testpoint.allReasons", { defaultValue: "All reasons" })}
                options={[
                  { value: "__all__", label: t("testpoint.allReasons", { defaultValue: "All reasons" }) },
                  ...["quote_unverified", "inferred", "low_confidence", "dedup", "element_level"].map(
                    (reason) => ({
                      value: reason,
                      label: t(`testpoint.reason.${reason}`, { defaultValue: reason }),
                    }),
                  ),
                ]}
              />
              <button
                type="button"
                onClick={() => void load()}
                className="rounded-xl border border-border p-2 text-muted-foreground hover:bg-muted hover:text-foreground"
                aria-label={t("Refresh", { defaultValue: "Refresh" })}
              >
                <RefreshCw className="h-4 w-4" aria-hidden />
              </button>
            </div>

            {/* Bulk bar */}
            <div className="flex flex-wrap items-center gap-2 rounded-xl border border-border bg-card px-3 py-2 text-sm">
              <span className="text-muted-foreground">
                {selected.size > 0
                  ? t("testpoint.selectedCount", {
                      defaultValue: "{{count}} selected ({{approved}} generatable)",
                      count: selected.size,
                      approved: approvedSelected.length,
                    })
                  : t("testpoint.bulkHint", {
                      defaultValue: "Select test points for bulk actions; points that need attention are pinned to the top.",
                    })}
              </span>
              <span
                className="hidden text-[10.5px] text-muted-foreground/70 lg:inline"
                title={t("testpoint.shortcutHintTitle", { defaultValue: "Keyboard review" })}
              >
                {t("testpoint.shortcutHint", {
                  defaultValue: "j/k move · a approve · r reject · s accept expert · x select · e edit",
                })}
              </span>
              <div className="ml-auto flex flex-wrap gap-2">
                <Button
                  size="sm"
                  variant="secondary"
                  disabled={verifiedPendingCount === 0}
                  title={t("testpoint.approveVerifiedHint", {
                    defaultValue: "Approves only test points that are pending review with verified source quotes",
                  })}
                  onClick={approveVerifiedPending}
                >
                  {t("testpoint.approveVerified", {
                    defaultValue: "Approve verified pending ({{count}})",
                    count: verifiedPendingCount,
                  })}
                </Button>
                <Button
                  size="sm"
                  variant="secondary"
                  disabled={expertAgreedIds.length === 0}
                  title={t("testpoint.expert.approveAgreedHint", {
                    defaultValue: "Approves every pending point the expert endorsed — the click is your decision",
                  })}
                  onClick={approveExpertAgreed}
                >
                  {t("testpoint.expert.approveAgreed", {
                    defaultValue: "Approve expert-agreed ({{count}})",
                    count: expertAgreedIds.length,
                  })}
                </Button>
                <Button size="sm" variant="secondary" onClick={approveAllVisible}>
                  {t("testpoint.approveVisible", { defaultValue: "Approve all pending" })}
                </Button>
                <Button
                  size="sm"
                  variant="secondary"
                  disabled={selected.size === 0}
                  onClick={() => void handleReview([...selected], "approve")}
                >
                  {t("testpoint.approve", { defaultValue: "Approve" })}
                </Button>
                <Button
                  size="sm"
                  variant="secondary"
                  disabled={selected.size === 0}
                  onClick={() => void handleReview([...selected], "reject")}
                >
                  {t("testpoint.reject", { defaultValue: "Reject" })}
                </Button>
                <Button
                  size="sm"
                  variant="secondary"
                  disabled={selected.size === 0}
                  onClick={() => void handleDelete([...selected])}
                >
                  {t("Delete", { defaultValue: "Delete" })}
                </Button>
                <Button
                  size="sm"
                  variant="danger"
                  icon={<Trash2 className="h-3.5 w-3.5" />}
                  disabled={total === 0}
                  onClick={() => setConfirmingClear(true)}
                >
                  {t("testpoint.clearAll", { defaultValue: "Clear all" })}
                </Button>
                {selected.size > 0 && scenarios.length > 0 && (
                  <span className="flex items-center gap-1">
                    <Select
                      aria-label={t("testpoint.moveTo", { defaultValue: "Move to scenario…" })}
                      className="py-1.5 text-xs"
                      value={moveTarget || "__placeholder__"}
                      onChange={(v) => setMoveTarget(v === "__placeholder__" ? "" : v)}
                      placeholder={t("testpoint.moveTo", { defaultValue: "Move to scenario…" })}
                      options={[
                        { value: "__placeholder__", label: t("testpoint.moveTo", { defaultValue: "Move to scenario…" }) },
                        { value: "none", label: t("testpoint.unscoped", { defaultValue: "Cross-scenario / General" }) },
                        ...scenarios.map((scenario) => ({
                          value: String(scenario.id),
                          label: scenario.name,
                        })),
                      ]}
                    />
                    <Button
                      size="sm"
                      variant="secondary"
                      disabled={moveTarget === ""}
                      onClick={() => {
                        void handleMove(
                          [...selected],
                          moveTarget === "none" ? null : Number(moveTarget),
                        );
                        setMoveTarget("");
                      }}
                    >
                      {t("testpoint.moveApply", { defaultValue: "Move" })}
                    </Button>
                  </span>
                )}
                <Button
                  size="sm"
                  variant="secondary"
                  icon={<Plus className="h-3.5 w-3.5" />}
                  onClick={() => setAdding(true)}
                >
                  {t("testpoint.add", { defaultValue: "Add test point" })}
                </Button>
                <Button
                  size="sm"
                  disabled={approvedSelected.length === 0}
                  icon={<FlaskConical className="h-3.5 w-3.5" />}
                  onClick={() => setGenerating(true)}
                >
                  {t("testpoint.generate", {
                    defaultValue: "Generate cases ({{count}})",
                    count: approvedSelected.length,
                  })}
                </Button>
                <Link
                  href={`/automation?points=${approvedSelected.map((p) => p.id).join(",")}`}
                  className={approvedSelected.length === 0 ? "pointer-events-none" : ""}
                >
                  <Button
                    size="sm"
                    variant="secondary"
                    disabled={approvedSelected.length === 0}
                    icon={<Globe className="h-3.5 w-3.5" />}
                  >
                    {t("webauto.pointsAction", {
                      defaultValue: "Generate automation scripts",
                    })}
                  </Button>
                </Link>
              </div>
            </div>

            {error && <InlineAlert tone="danger">{error}</InlineAlert>}

            {/* Point list grouped by scenario */}
            <div className="min-h-0 flex-1 space-y-4 overflow-y-auto pr-1">
              {loading && points.length === 0 ? (
                <p className="py-16 text-center text-sm text-muted-foreground">
                  {t("Loading", { defaultValue: "Loading…" })}
                </p>
              ) : points.length === 0 ? (
                <EmptyState
                  icon={<ClipboardCheck className="h-8 w-8" aria-hidden />}
                  title={t("testpoint.noPoints", { defaultValue: "No test points match the filters" })}
                />
              ) : (
                (() => {
                  // Render at most `renderLimit` cards — long batches stay
                  // responsive; a "load more" button extends the window.
                  let remaining = renderLimit;
                  const sections: React.ReactNode[] = [];
                  let rendered = 0;
                  for (const [key, group] of pointsByScenario.entries()) {
                    if (remaining <= 0) break;
                    const shown = group.slice(0, remaining);
                    remaining -= shown.length;
                    rendered += shown.length;
                    sections.push(
                      <div key={key}>
                        <p className="mb-2 text-xs font-medium text-muted-foreground">
                          {key === "none"
                            ? t("testpoint.unscoped", { defaultValue: "Cross-scenario / General" })
                            : (scenarioById.get(Number(key))?.name ?? key)}
                          <span className="ml-1.5 text-muted-foreground/70">
                            ({group.length})
                          </span>
                        </p>
                        <div className="space-y-2.5">
                          {shown.map((point) => (
                            <PointCard
                              key={point.id}
                              point={point}
                              focused={point.id === focusPointId || point.id === cursorId}
                              selected={selected.has(point.id)}
                              onToggleSelect={toggleSelect}
                              onApprove={(id) => void handleReview([id], "approve")}
                              onReject={(id) => void handleReview([id], "reject")}
                              onEdit={setEditing}
                              onDelete={(id) => void handleDelete([id])}
                            />
                          ))}
                        </div>
                      </div>,
                    );
                  }
                  if (rendered < points.length) {
                    sections.push(
                      <div key="__more" className="flex justify-center pt-1">
                        <Button
                          variant="secondary"
                          size="sm"
                          onClick={() => setRenderLimit((v) => v + 100)}
                        >
                          {t("testpoint.loadMore", {
                            defaultValue: "Load more (showing {{shown}}/{{total}})",
                            shown: rendered,
                            total: points.length,
                          })}
                        </Button>
                      </div>,
                    );
                  }
                  return sections;
                })()
              )}

              {/* Coverage matrix */}
              {coverage && coverage.matrix.length > 0 && (
                <CoverageTable
                  coverage={coverage}
                  collapsed={coverageCollapsed}
                  onToggleCollapsed={() => setCoverageCollapsed((v) => !v)}
                />
              )}
            </div>
          </section>
        </div>
      )}

      {/* Edit dialog */}
      {editing && batchId && (
        <PointEditDialog
          point={editing}
          scenarios={scenarios}
          onClose={() => setEditing(null)}
          onSaved={async () => {
            setEditing(null);
            await load();
          }}
        />
      )}

      {/* Add dialog */}
      {adding && batchId && (
        <PointAddDialog
          batchId={batchId}
          scenarios={scenarios}
          onClose={() => setAdding(false)}
          onSaved={async () => {
            setAdding(false);
            await load();
          }}
        />
      )}

      {/* Generate dialog */}
      {generating && batchId && (
        <GenerateDialog
          batchId={batchId}
          points={approvedSelected}
          onClose={() => setGenerating(false)}
        />
      )}

      {/* Expert review dialog */}
      {expertReviewOpen && batchId && (
        <ExpertReviewDialog
          batchId={batchId}
          selectedIds={[...selected]}
          pendingCount={batch?.pending_count ?? 0}
          onClose={() => setExpertReviewOpen(false)}
          onDone={() => void load()}
        />
      )}

      {/* Clear-all confirmation */}
      {confirmingClear && (
        <Dialog
          open
          alert
          title={t("testpoint.clearAllTitle", { defaultValue: "Delete all test points" })}
          onClose={() => setConfirmingClear(false)}
          footer={
            <>
              <Button variant="secondary" onClick={() => setConfirmingClear(false)}>
                {t("Cancel", { defaultValue: "Cancel" })}
              </Button>
              <Button
                variant="danger"
                icon={<Trash2 className="h-4 w-4" />}
                disabled={clearing}
                onClick={() => void handleClearAll()}
              >
                {clearing ? (
                  <Loader2 className="h-4 w-4 animate-spin" />
                ) : (
                  t("testpoint.clearAllConfirm", { defaultValue: "Confirm deletion" })
                )}
              </Button>
            </>
          }
        >
          <p className="text-sm text-muted-foreground">
            {t("testpoint.clearAllHint", {
              defaultValue:
                "This will delete all {{count}} test points in this batch and their links to cases (the cases themselves are kept). This cannot be undone.",
              count: total,
            })}
          </p>
        </Dialog>
      )}

      {/* Batch delete confirmation */}
      {confirmingBatchDelete && (
        <Dialog
          open
          alert
          title={t("testpoint.deleteBatchTitle", { defaultValue: "Delete analysis batch" })}
          onClose={() => setConfirmingBatchDelete(false)}
          footer={
            <>
              <Button variant="secondary" onClick={() => setConfirmingBatchDelete(false)}>
                {t("Cancel", { defaultValue: "Cancel" })}
              </Button>
              <Button
                variant="danger"
                icon={<Trash2 className="h-4 w-4" />}
                disabled={batchDeleteBusy}
                onClick={() => void handleDeleteBatch()}
              >
                {batchDeleteBusy ? (
                  <Loader2 className="h-4 w-4 animate-spin" />
                ) : (
                  t("testpoint.clearAllConfirm", { defaultValue: "Confirm deletion" })
                )}
              </Button>
            </>
          }
        >
          <p className="text-sm text-muted-foreground">
            {t("testpoint.deleteBatchHint", {
              defaultValue:
                "This will delete the batch \"{{name}}\" with all {{count}} test points and its scenarios (generated cases are kept). This cannot be undone.",
              name: (detail?.batch.objective || batchId).slice(0, 40),
              count: total,
            })}
          </p>
        </Dialog>
      )}

      {/* Point delete confirmation (single + bulk share one dialog) */}
      <ConfirmDialog
        open={pendingDeleteIds !== null}
        title={t("testpoint.confirmDeleteTitle", { defaultValue: "Delete test points" })}
        confirmLabel={t("Delete", { defaultValue: "Delete" })}
        tone="danger"
        busy={deleteBusy}
        onConfirm={() => void confirmDelete()}
        onCancel={() => setPendingDeleteIds(null)}
      >
        {t("testpoint.confirmDeleteBody", {
          defaultValue:
            "{{count}} test point(s) will be permanently deleted. This cannot be undone.",
          count: pendingDeleteIds?.length ?? 0,
        })}
      </ConfirmDialog>

      {/* Scenario delete confirmation */}
      {deletingScenario && (
        <Dialog
          open
          alert
          title={t("testpoint.deleteScenarioTitle", { defaultValue: "Delete scenario" })}
          onClose={() => setDeletingScenario(null)}
          footer={
            <>
              <Button variant="secondary" onClick={() => setDeletingScenario(null)}>
                {t("Cancel", { defaultValue: "Cancel" })}
              </Button>
              <Button
                variant="danger"
                icon={<Trash2 className="h-4 w-4" />}
                onClick={() => void handleDeleteScenario()}
              >
                {t("testpoint.clearAllConfirm", { defaultValue: "Confirm deletion" })}
              </Button>
            </>
          }
        >
          <p className="text-sm text-muted-foreground">
            {t("testpoint.deleteScenarioHint", {
              defaultValue:
                "This will delete the scenario \"{{name}}\". Its test points are not deleted; they move to \"Cross-scenario / General\".",
              name: deletingScenario.name,
            })}
          </p>
        </Dialog>
      )}
    </div>
  );
}
