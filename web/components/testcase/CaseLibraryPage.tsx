"use client";

import { Suspense, useCallback, useEffect, useMemo, useRef, useState } from "react";
import Link from "next/link";
import { usePathname, useRouter, useSearchParams } from "next/navigation";
import {
  ChevronLeft,
  ChevronRight,
  Download,
  FlaskConical,
  ListChecks,
  Plus,
  RefreshCw,
  Search,
} from "lucide-react";
import { useTranslation } from "react-i18next";

import {
  Button,
  ConfirmDialog,
  EmptyState,
  FILTER_INPUT_CLASS,
  Select,
  Skeleton,
  StatusChip,
} from "@/shared/ui";
import { notify } from "@/lib/notifications";
import {
  deleteCases,
  listCases,
  listModules,
  setCasesStatus,
  testcaseStats,
} from "@/lib/testcase-api";
import {
  CASE_TYPES,
  PRIORITIES,
  TEST_CATEGORIES,
  type CaseLibraryStats,
  type CaseModule,
  type TestCase,
} from "@/lib/testcase-types";
import { TestcaseCard } from "@/components/testcase/TestcaseCard";
import { CaseDetailDrawer, CaseEditDialog } from "@/components/testcase/CaseEditAndDetail";
import { exportCasesToExcel } from "@/components/testcase/export-excel";
import { exportCasesToCsv, exportCasesToJson } from "@/components/testcase/export-formats";

const STATUS_TABS = ["", "draft", "adopted", "archived"] as const;
const PAGE_SIZE = 50;
/** Export walks the list endpoint in pages until every matching case is in. */
const EXPORT_PAGE = 1000;

const FILTER_KEYS = ["module", "case_type", "test_category", "priority", "status", "q"] as const;
type FilterKey = (typeof FILTER_KEYS)[number];

type PendingDelete = { kind: "single"; id: number } | { kind: "bulk" } | null;

/**
 * `/cases` — the test-case library: stats, filters, server-side pagination,
 * bulk lifecycle actions (adopt / archive / delete), and Excel/CSV/JSON export.
 *
 * Filters and the page number live in the URL, so a refresh, a share or the
 * back button lands on exactly the same view.
 */
function CaseLibraryPageInner() {
  const { t } = useTranslation();
  const router = useRouter();
  const pathname = usePathname();
  const searchParams = useSearchParams();

  // Filters are read from the URL — the single source of truth.
  const filters = useMemo(() => {
    const out = {} as Record<FilterKey, string>;
    for (const key of FILTER_KEYS) out[key] = searchParams.get(key) ?? "";
    return out;
  }, [searchParams]);
  const page = Math.max(1, Number(searchParams.get("page")) || 1);

  const [cases, setCases] = useState<TestCase[]>([]);
  const [total, setTotal] = useState(0);
  const [stats, setStats] = useState<CaseLibraryStats | null>(null);
  const [modules, setModules] = useState<CaseModule[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState("");

  // The search box is local state debounced into the URL; everything else
  // writes the URL immediately.
  const [queryInput, setQueryInput] = useState(filters.q);
  const lastPushedQuery = useRef(filters.q);
  useEffect(() => {
    if (filters.q !== lastPushedQuery.current) {
      lastPushedQuery.current = filters.q;
      setQueryInput(filters.q);
    }
  }, [filters.q]);

  const setParams = useCallback(
    (updates: Partial<Record<FilterKey | "page", string>>) => {
      const next = new URLSearchParams(searchParams.toString());
      for (const [key, value] of Object.entries(updates)) {
        if (value) next.set(key, value);
        else next.delete(key);
      }
      const qs = next.toString();
      router.replace(qs ? `${pathname}?${qs}` : pathname, { scroll: false });
    },
    [searchParams, router, pathname],
  );

  const setFilter = useCallback(
    (key: FilterKey, value: string) => setParams({ [key]: value, page: "" }),
    [setParams],
  );

  useEffect(() => {
    const timer = setTimeout(() => {
      if (queryInput !== filters.q) {
        lastPushedQuery.current = queryInput;
        setFilter("q", queryInput);
      }
    }, 250);
    return () => clearTimeout(timer);
  }, [queryInput, filters.q, setFilter]);

  const [selected, setSelected] = useState<Set<number>>(new Set());
  const [editing, setEditing] = useState<TestCase | null>(null);
  const [detailCase, setDetailCase] = useState<TestCase | null>(null);
  const [pendingDelete, setPendingDelete] = useState<PendingDelete>(null);
  const [deleteBusy, setDeleteBusy] = useState(false);

  const load = useCallback(async () => {
    setLoading(true);
    setError("");
    try {
      const [listResult, statsResult, moduleResult] = await Promise.all([
        listCases({ ...filters, limit: PAGE_SIZE, offset: (page - 1) * PAGE_SIZE }),
        testcaseStats(),
        listModules(),
      ]);
      // A stale page number (e.g. after deleting the last row of the last
      // page) comes back empty while cases exist — step back one page.
      if (listResult.cases.length === 0 && listResult.total > 0 && page > 1) {
        setParams({ page: String(Math.ceil(listResult.total / PAGE_SIZE)) });
        return;
      }
      setCases(listResult.cases);
      setTotal(listResult.total);
      setStats(statsResult);
      setModules(moduleResult);
      setSelected(new Set());
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err));
    } finally {
      setLoading(false);
    }
  }, [filters, page, setParams]);

  useEffect(() => {
    void load();
  }, [load]);

  const toggleSelect = useCallback((id: number) => {
    setSelected((prev) => {
      const next = new Set(prev);
      if (next.has(id)) next.delete(id);
      else next.add(id);
      return next;
    });
  }, []);

  const selectedIds = useMemo(() => [...selected], [selected]);

  const visibleIds = useMemo(
    () =>
      cases.filter((c) => typeof c.id === "number").map((c) => c.id as number),
    [cases],
  );
  const allSelected = visibleIds.length > 0 && visibleIds.every((id) => selected.has(id));
  const toggleSelectAll = useCallback(() => {
    setSelected(allSelected ? new Set() : new Set(visibleIds));
  }, [allSelected, visibleIds]);

  const bulkSetStatus = useCallback(
    async (action: "adopted" | "archived") => {
      if (selectedIds.length === 0) return;
      try {
        await setCasesStatus(selectedIds, action);
        await load();
      } catch (err) {
        setError(err instanceof Error ? err.message : String(err));
      }
    },
    [selectedIds, load],
  );

  const confirmDelete = useCallback(async () => {
    if (!pendingDelete) return;
    setDeleteBusy(true);
    try {
      const count = pendingDelete.kind === "single" ? 1 : selectedIds.length;
      await deleteCases(pendingDelete.kind === "single" ? [pendingDelete.id] : selectedIds);
      setPendingDelete(null);
      notify(
        t("testcase.deletedToast", {
          defaultValue: "{{count}} case(s) deleted",
          count,
        }),
        { tone: "success" },
      );
      await load();
    } catch (err) {
      const message = err instanceof Error ? err.message : String(err);
      setError(message);
      notify(message, { tone: "error" });
    } finally {
      setDeleteBusy(false);
    }
  }, [pendingDelete, selectedIds, load, t]);

  const handleAdopt = useCallback(
    async (id: number) => {
      await setCasesStatus([id], "adopted");
      await load();
    },
    [load],
  );

  const handleExport = useCallback(
    async (format: "excel" | "csv" | "json") => {
      // Page through the full filtered result set — a single 1000-row call
      // would silently drop everything past the endpoint cap.
      const all: TestCase[] = [];
      for (let offset = 0; ; offset += EXPORT_PAGE) {
        const { cases: chunk, total: grand } = await listCases({
          ...filters,
          limit: EXPORT_PAGE,
          offset,
        });
        all.push(...chunk);
        if (all.length >= grand || chunk.length === 0) break;
      }
      if (format === "csv") exportCasesToCsv(all, t);
      else if (format === "json") exportCasesToJson(all);
      else await exportCasesToExcel(all, t);
      notify(
        t("testcase.exportedToast", {
          defaultValue: "Exported {{count}} cases ({{format}})",
          count: all.length,
          format: format.toUpperCase(),
        }),
        { tone: "success" },
      );
    },
    [filters, t],
  );

  const pageCount = Math.max(1, Math.ceil(total / PAGE_SIZE));

  return (
    <div className="mx-auto flex h-full w-full max-w-7xl flex-col gap-4 overflow-hidden p-4 lg:p-6">
      <header className="flex flex-wrap items-center gap-3">
        <span className="flex h-10 w-10 items-center justify-center rounded-xl bg-primary/10 text-primary">
          <ListChecks className="h-5 w-5" aria-hidden />
        </span>
        <div className="min-w-0 flex-1">
          <h1 className="text-lg font-semibold text-foreground">
            {t("testcase.libraryTitle", { defaultValue: "Case Library" })}
          </h1>
          <p className="text-xs text-muted-foreground">
            {stats
              ? t("testcase.librarySummary", {
                  defaultValue: "{{total}} cases · {{modules}} modules",
                  total: stats.total,
                  modules: stats.module_count,
                })
              : " "}
          </p>
        </div>
        <div className="flex items-center gap-2">
          <div className="flex overflow-hidden rounded-xl border border-border">
            <Button
              variant="secondary"
              size="sm"
              icon={<Download className="h-4 w-4" />}
              onClick={() => void handleExport("excel")}
              disabled={total === 0}
              className="rounded-none border-0"
            >
              {t("testcase.export", { defaultValue: "Export Excel" })}
            </Button>
            <Button
              variant="secondary"
              size="sm"
              onClick={() => void handleExport("csv")}
              disabled={total === 0}
              className="rounded-none border-0 border-l border-border"
            >
              {"CSV"}
            </Button>
            <Button
              variant="secondary"
              size="sm"
              onClick={() => void handleExport("json")}
              disabled={total === 0}
              className="rounded-none border-0 border-l border-border"
            >
              {"JSON"}
            </Button>
          </div>
          <Link href="/test-design">
            <Button size="sm" icon={<FlaskConical className="h-4 w-4" />}>
              {t("testcase.gotoDesign", { defaultValue: "Generate cases" })}
            </Button>
          </Link>
        </div>
      </header>

      {/* Priority distribution */}
      {stats && stats.total > 0 && (
        <div className="flex flex-wrap gap-2">
          {PRIORITIES.map((p) => (
            <StatusChip key={p} tone="neutral">
              {p}: {stats.by_priority[p] ?? 0}
            </StatusChip>
          ))}
          {Object.entries(stats.by_status).map(([status, n]) => (
            <StatusChip
              key={status}
              tone={status === "adopted" ? "success" : status === "draft" ? "info" : "neutral"}
            >
              {t(`testcase.status.${status}`, { defaultValue: status })}: {n}
            </StatusChip>
          ))}
          {(stats.stale_count ?? 0) > 0 && (
            <StatusChip tone="danger">
              {t("testcase.staleCount", {
                defaultValue: "Requirement changed: {{count}}",
                count: stats.stale_count ?? 0,
              })}
            </StatusChip>
          )}
        </div>
      )}

      {/* Filters */}
      <div className="flex flex-wrap items-center gap-2">
        <div className="relative">
          <Search
            className="pointer-events-none absolute left-3 top-1/2 h-4 w-4 -translate-y-1/2 text-muted-foreground"
            aria-hidden
          />
          <input
            className={`${FILTER_INPUT_CLASS} pl-9`}
            placeholder={t("testcase.searchPlaceholder", { defaultValue: "Search title / requirement…" })}
            value={queryInput}
            onChange={(e) => setQueryInput(e.target.value)}
          />
        </div>
        <Select
          aria-label={t("testcase.allModules", { defaultValue: "All modules" })}
          value={filters.module || "__all__"}
          onChange={(v) => setFilter("module", v === "__all__" ? "" : v)}
          placeholder={t("testcase.allModules", { defaultValue: "All modules" })}
          options={[
            { value: "__all__", label: t("testcase.allModules", { defaultValue: "All modules" }) },
            ...modules.map((m) => ({ value: m.name, label: `${m.name} (${m.case_count})` })),
          ]}
        />
        <Select
          aria-label={t("testcase.allTypes", { defaultValue: "All types" })}
          value={filters.case_type || "__all__"}
          onChange={(v) => setFilter("case_type", v === "__all__" ? "" : v)}
          placeholder={t("testcase.allTypes", { defaultValue: "All types" })}
          options={[
            { value: "__all__", label: t("testcase.allTypes", { defaultValue: "All types" }) },
            ...CASE_TYPES.map((type) => ({
              value: type,
              label: t(`testcase.type.${type}`, { defaultValue: type }),
            })),
          ]}
        />
        <Select
          aria-label={t("testcase.allCategories", { defaultValue: "All categories" })}
          value={filters.test_category || "__all__"}
          onChange={(v) => setFilter("test_category", v === "__all__" ? "" : v)}
          placeholder={t("testcase.allCategories", { defaultValue: "All categories" })}
          options={[
            { value: "__all__", label: t("testcase.allCategories", { defaultValue: "All categories" }) },
            ...TEST_CATEGORIES.map((category) => ({
              value: category,
              label: t(`testcase.category.${category}`, { defaultValue: category }),
            })),
          ]}
        />
        <Select
          aria-label={t("testcase.allPriorities", { defaultValue: "All priorities" })}
          value={filters.priority || "__all__"}
          onChange={(v) => setFilter("priority", v === "__all__" ? "" : v)}
          placeholder={t("testcase.allPriorities", { defaultValue: "All priorities" })}
          options={[
            { value: "__all__", label: t("testcase.allPriorities", { defaultValue: "All priorities" }) },
            ...PRIORITIES.map((p) => ({ value: p, label: p })),
          ]}
        />
        <div className="flex overflow-hidden rounded-xl border border-border">
          {STATUS_TABS.map((status) => (
            <button
              key={status || "all"}
              type="button"
              onClick={() => setFilter("status", status)}
              className={`px-3 py-2 text-xs font-medium transition-colors ${
                filters.status === status
                  ? "bg-primary text-primary-foreground"
                  : "bg-background text-muted-foreground hover:bg-muted"
              }`}
            >
              {status
                ? t(`testcase.status.${status}`, { defaultValue: status })
                : t("testcase.status.all", { defaultValue: "All" })}
            </button>
          ))}
        </div>
        <button
          type="button"
          onClick={() => void load()}
          className="rounded-xl border border-border p-2 text-muted-foreground hover:bg-muted hover:text-foreground"
          aria-label={t("Refresh", { defaultValue: "Refresh" })}
        >
          <RefreshCw className="h-4 w-4" aria-hidden />
        </button>
        {visibleIds.length > 0 && (
          <button
            type="button"
            onClick={toggleSelectAll}
            className={`rounded-xl border px-3 py-2 text-xs font-medium transition-colors ${
              allSelected
                ? "border-primary bg-primary/10 text-primary"
                : "border-border bg-background text-muted-foreground hover:bg-muted hover:text-foreground"
            }`}
          >
            {allSelected
              ? t("testcase.clearSelection", { defaultValue: "Clear selection" })
              : t("testcase.selectAll", {
                  defaultValue: "Select all ({{count}})",
                  count: visibleIds.length,
                })}
          </button>
        )}
      </div>

      {/* Bulk action bar */}
      {selectedIds.length > 0 && (
        <div className="flex items-center gap-2 rounded-xl border border-primary/30 bg-primary/5 px-4 py-2 text-sm">
          <span className="text-foreground">
            {t("testcase.selectedCount", {
              defaultValue: "{{count}} selected",
              count: selectedIds.length,
            })}
          </span>
          <div className="ml-auto flex gap-2">
            <Button size="sm" variant="secondary" onClick={() => void bulkSetStatus("adopted")}>
              {t("testcase.adopt", { defaultValue: "Adopt" })}
            </Button>
            <Button size="sm" variant="secondary" onClick={() => void bulkSetStatus("archived")}>
              {t("testcase.archive", { defaultValue: "Archive" })}
            </Button>
            <Button
              size="sm"
              variant="danger"
              onClick={() => setPendingDelete({ kind: "bulk" })}
            >
              {t("Delete", { defaultValue: "Delete" })}
            </Button>
          </div>
        </div>
      )}

      {error && (
        <p className="rounded-xl bg-destructive/10 px-4 py-2 text-sm text-destructive">{error}</p>
      )}

      {/* List */}
      <div className="min-h-0 flex-1 space-y-3 overflow-y-auto pr-1">
        {loading && cases.length === 0 ? (
          <div className="space-y-3" aria-busy="true">
            {Array.from({ length: 4 }).map((_, i) => (
              <div key={i} className="rounded-xl border border-border bg-card p-4">
                <Skeleton className="mb-2 h-4 w-1/3" />
                <Skeleton className="mb-2 h-3 w-2/3" />
                <Skeleton className="h-3 w-1/2" />
              </div>
            ))}
          </div>
        ) : cases.length === 0 ? (
          <EmptyState
            icon={<Plus className="h-8 w-8" aria-hidden />}
            title={t("testcase.emptyLibrary", { defaultValue: "No test cases yet" })}
            description={t("testcase.emptyLibraryHint", {
              defaultValue: "Head to Test Design to generate your first cases.",
            })}
          />
        ) : (
          cases.map((testCase, index) => (
            <TestcaseCard
              key={testCase.id ?? `${page}-${index}`}
              testCase={testCase}
              ordinal={(page - 1) * PAGE_SIZE + index + 1}
              selectable
              selected={typeof testCase.id === "number" && selected.has(testCase.id)}
              onToggleSelect={toggleSelect}
              onAdopt={(id) => void handleAdopt(id)}
              onDelete={(id) => setPendingDelete({ kind: "single", id })}
              onEdit={(c) => setEditing(c)}
              onDetail={(c) => setDetailCase(c)}
            />
          ))
        )}
      </div>

      {/* Pagination */}
      {total > 0 && (
        <div className="flex items-center justify-between gap-3 border-t border-border pt-3 text-xs text-muted-foreground">
          <span className="tabular-nums">
            {t("testcase.pageInfo", {
              defaultValue: "Page {{page}} of {{pages}} · {{total}} cases",
              page,
              pages: pageCount,
              total,
            })}
          </span>
          <div className="flex items-center gap-1">
            <Button
              variant="secondary"
              size="sm"
              icon={<ChevronLeft className="h-4 w-4" />}
              disabled={page <= 1 || loading}
              onClick={() => setParams({ page: String(page - 1) })}
            >
              {t("testcase.pagePrev", { defaultValue: "Previous" })}
            </Button>
            <Button
              variant="secondary"
              size="sm"
              icon={<ChevronRight className="h-4 w-4" />}
              disabled={page >= pageCount || loading}
              onClick={() => setParams({ page: String(page + 1) })}
            >
              {t("testcase.pageNext", { defaultValue: "Next" })}
            </Button>
          </div>
        </div>
      )}

      <ConfirmDialog
        open={pendingDelete !== null}
        title={
          pendingDelete?.kind === "bulk"
            ? t("testcase.confirmBulkDeleteTitle", { defaultValue: "Delete selected cases" })
            : t("testcase.confirmDeleteTitle", { defaultValue: "Delete test case" })
        }
        confirmLabel={t("Delete", { defaultValue: "Delete" })}
        tone="danger"
        busy={deleteBusy}
        onConfirm={() => void confirmDelete()}
        onCancel={() => setPendingDelete(null)}
      >
        {pendingDelete?.kind === "bulk"
          ? t("testcase.confirmBulkDeleteBody", {
              defaultValue:
                "The selected {{count}} cases will be permanently deleted. This cannot be undone.",
              count: selectedIds.length,
            })
          : t("testcase.confirmDeleteBody", {
              defaultValue: "This case will be permanently deleted. This cannot be undone.",
            })}
      </ConfirmDialog>

      {editing && (
        <CaseEditDialog
          testCase={editing}
          onClose={() => setEditing(null)}
          onSaved={async () => {
            setEditing(null);
            await load();
          }}
        />
      )}
      {detailCase && (
        <CaseDetailDrawer testCase={detailCase} onClose={() => setDetailCase(null)} />
      )}
    </div>
  );
}

export default function CaseLibraryPage() {
  return (
    <Suspense fallback={null}>
      <CaseLibraryPageInner />
    </Suspense>
  );
}
