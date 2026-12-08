"use client";

import { memo, useState } from "react";
import Link from "next/link";
import { AlertTriangle, Check, ChevronDown, Pencil, Trash2 } from "lucide-react";
import { useTranslation } from "react-i18next";

import { cn, StatusChip } from "@/shared/ui";
import { QuoteList } from "@/components/testcase/QuoteList";
import { StepsList } from "@/components/testcase/StepsList";
import {
  CASE_TYPE_ACCENT,
  CATEGORY_ACCENT,
  PRIORITY_TONE,
  type CasePriority,
  type TestCase,
  type TestCaseType,
  type TestCategory,
} from "@/lib/testcase-types";

interface TestcaseCardProps {
  testCase: TestCase;
  /** Ordinal within the current list / generation run. */
  ordinal?: number;
  /** Streaming highlight while the run is in flight. */
  isNew?: boolean;
  selectable?: boolean;
  selected?: boolean;
  onToggleSelect?: (id: number) => void;
  onEdit?: (testCase: TestCase) => void;
  /** Open the full detail drawer. */
  onDetail?: (testCase: TestCase) => void;
  onDelete?: (id: number) => void;
  /** Flip a draft to adopted ("采纳"). */
  onAdopt?: (id: number) => void;
}

function accentFor(testCase: TestCase): string {
  if (testCase.test_category) {
    return (
      CATEGORY_ACCENT[testCase.test_category as TestCategory] ?? "bg-muted-foreground"
    );
  }
  return CASE_TYPE_ACCENT[testCase.case_type as TestCaseType] ?? "bg-muted-foreground";
}

function toneFor(priority: string) {
  return PRIORITY_TONE[priority as CasePriority] ?? "neutral";
}

/**
 * One test case as a card: title + badges up top, preconditions and the
 * step/expected table below. Used by both the generation stream (draft,
 * adoptable) and the library list (persisted, editable).
 */
export const TestcaseCard = memo(function TestcaseCard({
  testCase,
  ordinal,
  isNew = false,
  selectable = false,
  selected = false,
  onToggleSelect,
  onEdit,
  onDetail,
  onDelete,
  onAdopt,
}: TestcaseCardProps) {
  const { t } = useTranslation();
  const [expanded, setExpanded] = useState(isNew);
  const steps = Array.isArray(testCase.steps) ? testCase.steps : [];
  const category = testCase.test_category || "";
  const typeLabel = category
    ? t(`testcase.category.${category}`, { defaultValue: category })
    : t(`testcase.type.${testCase.case_type}`, { defaultValue: testCase.case_type });
  const methodLabel = t(`testcase.method.${testCase.design_method}`, {
    defaultValue: testCase.design_method,
  });
  const sourceRefs = Array.isArray(testCase.metadata?.source_refs)
    ? testCase.metadata.source_refs
    : [];
  const sourceRefTitles = sourceRefs
    .map((ref) => ref.title ?? ref.kb_name ?? ref.url ?? "")
    .filter((title) => title.trim() !== "");
  const requirementRefs = Array.isArray(testCase.requirement_refs)
    ? testCase.requirement_refs
    : [];
  const linkedPoints = Array.isArray(testCase.test_points) ? testCase.test_points : [];

  return (
    <article
      className={cn(
        "rounded-2xl border border-border bg-card shadow-sm transition-shadow",
        isNew && "ring-1 ring-primary/40",
        selected && "ring-2 ring-primary",
      )}
    >
      <header
        className="flex cursor-pointer items-start gap-3 px-4 py-3"
        role="button"
        tabIndex={0}
        aria-expanded={expanded}
        onClick={() => setExpanded((v) => !v)}
        onKeyDown={(event) => {
          // Nested controls (checkbox, buttons) handle their own keys.
          if (event.target !== event.currentTarget) return;
          if (event.key === "Enter" || event.key === " ") {
            event.preventDefault();
            setExpanded((v) => !v);
          }
        }}
      >
        {selectable && typeof testCase.id === "number" && (
          <input
            type="checkbox"
            className="mt-1 h-4 w-4 accent-[var(--primary)]"
            checked={selected}
            onChange={() => onToggleSelect?.(testCase.id as number)}
            onClick={(e) => e.stopPropagation()}
            aria-label={t("testcase.select", { defaultValue: "Select case" })}
          />
        )}
        <span
          aria-hidden
          className={cn("mt-1.5 h-2.5 w-2.5 shrink-0 rounded-full", accentFor(testCase))}
        />
        <div className="min-w-0 flex-1">
          <div className="flex flex-wrap items-center gap-2">
            {ordinal !== undefined && (
              <span className="text-xs text-muted-foreground">#{ordinal}</span>
            )}
            <h3 className="text-sm font-medium leading-snug text-foreground">
              {testCase.title}
            </h3>
            {testCase.stale === true && (
              <StatusChip tone="danger">
                <AlertTriangle className="mr-1 h-3 w-3" aria-hidden />
                {t("testcase.stale", { defaultValue: "Requirement changed" })}
              </StatusChip>
            )}
          </div>
          <div className="mt-1.5 flex flex-wrap items-center gap-1.5 text-xs">
            <StatusChip tone={toneFor(testCase.priority)}>
              {testCase.priority}
            </StatusChip>
            <StatusChip tone="neutral">{typeLabel}</StatusChip>
            <StatusChip tone="neutral">{methodLabel}</StatusChip>
            {testCase.module && (
              <span className="text-muted-foreground">{testCase.module}</span>
            )}
            {testCase.created_at ? (
              <span
                className="text-muted-foreground"
                title={t("testcase.createdAt", { defaultValue: "Created at" })}
              >
                {new Date(testCase.created_at * 1000).toLocaleString()}
              </span>
            ) : null}
            {testCase.status && (
              <StatusChip
                tone={
                  testCase.status === "adopted"
                    ? "success"
                    : testCase.status === "archived"
                      ? "neutral"
                      : "info"
                }
              >
                {t(`testcase.status.${testCase.status}`, {
                  defaultValue: testCase.status,
                })}
              </StatusChip>
            )}
          </div>
        </div>
        <ChevronDown
          aria-hidden
          className={cn(
            "mt-1 h-4 w-4 shrink-0 text-muted-foreground transition-transform",
            expanded && "rotate-180",
          )}
        />
      </header>

      {expanded && (
        <div className="border-t border-border px-4 py-3">
          {testCase.preconditions && (
            <p className="mb-3 text-xs text-muted-foreground">
              <span className="font-medium text-foreground">
                {t("testcase.preconditions", { defaultValue: "Preconditions" })}:
              </span>{" "}
              {testCase.preconditions}
            </p>
          )}
          <StepsList steps={steps} />
          {linkedPoints.length > 0 && (
            <div className="mt-3">
              <p className="mb-1 text-xs font-medium text-foreground">
                {t("testcase.linkedPoints", {
                  defaultValue: "Test Points ({{count}})",
                  count: linkedPoints.length,
                })}
              </p>
              <ul className="space-y-1">
                {linkedPoints.map((point) => (
                  <li key={point.id} className="text-xs">
                    <Link
                      href={`/test-points?batch=${encodeURIComponent(point.batch_id)}&point=${point.id}`}
                      className="text-primary hover:underline"
                    >
                      {point.title}
                    </Link>
                    {point.intent && (
                      <span className="ml-1.5 text-muted-foreground">— {point.intent}</span>
                    )}
                  </li>
                ))}
              </ul>
            </div>
          )}
          <QuoteList
            className="mt-2"
            quotes={requirementRefs}
            showVerifiedChip
            heading={t("testcase.requirementRefs", {
              defaultValue: "Source Quotes ({{count}})",
              count: requirementRefs.length,
            })}
          />
          {testCase.requirement_ref && (
            <p className="mt-3 text-xs text-muted-foreground">
              <span className="font-medium text-foreground">
                {t("testcase.requirementRef", { defaultValue: "Linked Requirement" })}:
              </span>{" "}
              {testCase.requirement_ref}
            </p>
          )}
          {sourceRefs.length > 0 && (
            <p
              className="mt-1.5 text-xs text-muted-foreground"
              title={sourceRefTitles.join("\n")}
            >
              <span className="font-medium text-foreground">
                {t("testcase.cardSourceRefs", {
                  defaultValue: "Cites {{count}} sources",
                  count: sourceRefs.length,
                })}
              </span>
              {sourceRefTitles.length > 0 &&
                `: ${sourceRefTitles.slice(0, 3).join("、")}${
                  sourceRefTitles.length > 3 ? " …" : ""
                }`}
            </p>
          )}

          {(onAdopt || onEdit || onDetail || onDelete) && (
            <div className="mt-3 flex items-center justify-end gap-2 border-t border-border pt-3">
              {onAdopt && typeof testCase.id === "number" && testCase.status !== "adopted" && (
                <button
                  type="button"
                  onClick={() => onAdopt(testCase.id as number)}
                  className="inline-flex items-center gap-1 rounded-lg bg-primary px-3 py-1.5 text-xs font-medium text-primary-foreground hover:brightness-95"
                >
                  <Check className="h-3.5 w-3.5" aria-hidden />
                  {t("testcase.adopt", { defaultValue: "Adopt" })}
                </button>
              )}
              {onDetail && (
                <button
                  type="button"
                  onClick={() => onDetail(testCase)}
                  className="inline-flex items-center gap-1 rounded-lg border border-border px-3 py-1.5 text-xs text-muted-foreground hover:bg-muted hover:text-foreground"
                >
                  {t("testcase.detail", { defaultValue: "Details" })}
                </button>
              )}
              {onEdit && (
                <button
                  type="button"
                  onClick={() => onEdit(testCase)}
                  className="inline-flex items-center gap-1 rounded-lg border border-border px-3 py-1.5 text-xs text-muted-foreground hover:bg-muted hover:text-foreground"
                >
                  <Pencil className="h-3.5 w-3.5" aria-hidden />
                  {t("Edit", { defaultValue: "Edit" })}
                </button>
              )}
              {onDelete && typeof testCase.id === "number" && (
                <button
                  type="button"
                  onClick={() => onDelete(testCase.id as number)}
                  className="inline-flex items-center gap-1 rounded-lg border border-border px-3 py-1.5 text-xs text-muted-foreground hover:bg-destructive/10 hover:text-destructive"
                >
                  <Trash2 className="h-3.5 w-3.5" aria-hidden />
                  {t("Delete", { defaultValue: "Delete" })}
                </button>
              )}
            </div>
          )}
        </div>
      )}
    </article>
  );
});
