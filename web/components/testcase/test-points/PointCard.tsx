"use client";

/**
 * test-points/PointCard.tsx — a single test-point card in the review list:
 * header chips (priority / category / methods / quote / review status),
 * expandable body with source quotes, and approve / reject / edit / delete
 * actions. Also hosts the quoteTone / reviewTone status→tone helpers.
 */
import { useState } from "react";
import { Check, ChevronDown, Pencil, X } from "lucide-react";
import { useTranslation } from "react-i18next";

import { cn, StatusChip, Tooltip } from "@/shared/ui";
import { QuoteList } from "@/components/testcase/QuoteList";
import {
  PRIORITY_TONE,
  type CasePriority,
  type TestPoint,
} from "@/lib/testcase-types";

function quoteTone(status: string): "success" | "warning" | "danger" | "neutral" {
  switch (status) {
    case "verified":
      return "success";
    case "partial":
      return "warning";
    case "manual":
      return "neutral";
    default:
      return "danger";
  }
}

function reviewTone(status: string): "info" | "success" | "danger" | "warning" | "neutral" {
  switch (status) {
    case "approved":
    case "added_manual":
      return "success";
    case "edited":
      return "info";
    case "rejected":
      return "danger";
    case "auto_approved":
      return "neutral";
    default:
      return "warning";
  }
}

function expertTone(verdict: string): "success" | "danger" | "warning" | "neutral" {
  switch (verdict) {
    case "approve":
      return "success";
    case "reject":
      return "danger";
    case "uncertain":
      return "warning";
    default:
      return "neutral";
  }
}

export function PointCard({
  point,
  focused = false,
  selected,
  onToggleSelect,
  onApprove,
  onReject,
  onEdit,
  onDelete,
}: {
  point: TestPoint;
  /** Deep-linked from the case library — expand + highlight on arrival. */
  focused?: boolean;
  selected: boolean;
  onToggleSelect: (id: number) => void;
  onApprove: (id: number) => void;
  onReject: (id: number) => void;
  onEdit: (point: TestPoint) => void;
  onDelete: (id: number) => void;
}) {
  const { t } = useTranslation();
  // Focused cards only mount after the points list loads, so the initial
  // state already sees the deep-link target — no effect needed.
  const [expanded, setExpanded] = useState(focused);
  const quotes = Array.isArray(point.source_quotes) ? point.source_quotes : [];

  return (
    <article
      id={`testpoint-${point.id}`}
      className={cn(
        "rounded-2xl border border-border bg-card shadow-sm transition-shadow",
        selected && "ring-2 ring-primary",
        focused && "ring-2 ring-info",
        point.review_status === "rejected" && "opacity-60",
      )}
    >
      <header className="flex items-start gap-3 px-4 py-3">
        <input
          type="checkbox"
          className="mt-1 h-4 w-4 accent-[var(--primary)]"
          checked={selected}
          onChange={() => onToggleSelect(point.id)}
          aria-label={t("testpoint.select", { defaultValue: "Select test point" })}
        />
        <div
          className="min-w-0 flex-1 cursor-pointer"
          role="button"
          tabIndex={0}
          aria-expanded={expanded}
          onClick={() => setExpanded((v) => !v)}
          onKeyDown={(event) => {
            if (event.target !== event.currentTarget) return;
            if (event.key === "Enter" || event.key === " ") {
              event.preventDefault();
              setExpanded((v) => !v);
            }
          }}
        >
          <div className="flex flex-wrap items-center gap-2">
            <h3 className="text-sm font-medium leading-snug text-foreground">{point.title}</h3>
            {point.needs_attention === true && (
              <Tooltip
                label={
                  (point.attention_reasons ?? [])
                    .map((reason) =>
                      t(`testpoint.reason.${reason}`, { defaultValue: reason }),
                    )
                    .join(";") || t("testpoint.attention", { defaultValue: "Needs attention" })
                }
                side="top"
              >
                <span className="inline-flex">
                  <StatusChip tone="warning">
                    {t("testpoint.attention", { defaultValue: "Needs attention" })}
                  </StatusChip>
                </span>
              </Tooltip>
            )}
            {point.stale === true && (
              <StatusChip tone="danger">
                {t("testpoint.stale", { defaultValue: "Requirement changed" })}
              </StatusChip>
            )}
          </div>
          <div className="mt-1.5 flex flex-wrap items-center gap-1.5 text-xs">
            <StatusChip tone={PRIORITY_TONE[point.priority_suggested as CasePriority] ?? "neutral"}>
              {point.priority_suggested}
            </StatusChip>
            <StatusChip tone="neutral">
              {t(`testcase.category.${point.test_category}`, {
                defaultValue: point.test_category,
              })}
            </StatusChip>
            {point.design_methods.map((method) => (
              <StatusChip key={method} tone="neutral">
                {t(`testcase.method.${method}`, { defaultValue: method })}
              </StatusChip>
            ))}
            {point.module && <span className="text-muted-foreground">{point.module}</span>}
            {point.created_at ? (
              <span
                className="text-muted-foreground"
                title={t("testpoint.createdAt", { defaultValue: "Created at" })}
              >
                {new Date(point.created_at * 1000).toLocaleString()}
              </span>
            ) : null}
            <StatusChip tone={quoteTone(point.quote_status)}>
              {t(`testpoint.quote.${point.quote_status}`, {
                defaultValue: point.quote_status,
              })}
            </StatusChip>
            <StatusChip tone={reviewTone(point.review_status)}>
              {t(`testpoint.review.${point.review_status}`, {
                defaultValue: point.review_status,
              })}
            </StatusChip>
            {point.ai_review && (
              <Tooltip
                label={`${point.ai_review.reviewer_name}: ${
                  point.ai_review.comment ||
                  t(`testpoint.expert.verdict.${point.ai_review.verdict}`, {
                    defaultValue: point.ai_review.verdict,
                  })
                }`}
                side="top"
              >
                <span className="inline-flex">
                  <StatusChip tone={expertTone(point.ai_review.verdict)}>
                    {t(`testpoint.expert.chip.${point.ai_review.verdict}`, {
                      defaultValue: `expert: ${point.ai_review.verdict}`,
                    })}
                  </StatusChip>
                </span>
              </Tooltip>
            )}
          </div>
        </div>
        <ChevronDown
          aria-hidden
          className={cn(
            "mt-1 h-4 w-4 shrink-0 cursor-pointer text-muted-foreground transition-transform",
            expanded && "rotate-180",
          )}
          onClick={() => setExpanded((v) => !v)}
        />
      </header>

      {expanded && (
        <div className="border-t border-border px-4 py-3">
          {point.intent && (
            <p className="mb-2 text-xs text-muted-foreground">
              <span className="font-medium text-foreground">
                {t("testpoint.intent", { defaultValue: "Test intent" })}:
              </span>{" "}
              {point.intent}
            </p>
          )}

          {/* Source quotes */}
          <QuoteList
            className="mb-2"
            quotes={quotes}
            showVerifiedChip
            heading={t("testpoint.quotes", {
              defaultValue: "Source quotes ({{count}})",
              count: quotes.length,
            })}
            emptyMessage={t("testpoint.noQuotes", {
              defaultValue: "No source quotes — this point was inferred; please double-check it.",
            })}
          />

          {point.origin && (
            <p
              className="mb-2 text-xs text-muted-foreground"
              title={String(point.origin.title ?? "")}
            >
              {t("testpoint.editedFrom", {
                defaultValue: "Edited by a human (AI original: \"{{title}}\")",
                title: String(point.origin.title ?? ""),
              })}
            </p>
          )}

          {/* Expert opinion (advisory — never changes status on its own) */}
          {point.ai_review && (
            <div className="mb-2 rounded-xl border border-border bg-muted/40 px-3 py-2">
              <div className="flex flex-wrap items-center gap-2">
                <StatusChip tone={expertTone(point.ai_review.verdict)}>
                  {t(`testpoint.expert.verdict.${point.ai_review.verdict}`, {
                    defaultValue: point.ai_review.verdict,
                  })}
                </StatusChip>
                <span className="text-xs font-medium text-foreground">
                  {point.ai_review.reviewer_name}
                </span>
                {(point.ai_review.members?.length ?? 0) > 0 && (
                  <span className="text-[11px] text-muted-foreground">
                    {point.ai_review.members!
                      .map((member) => `${member.name}: ${member.verdict}`)
                      .join(" · ")}
                  </span>
                )}
                {(point.updated_at ?? 0) > point.ai_review.reviewed_at && (
                  <span className="text-[11px] italic text-muted-foreground">
                    {t("testpoint.expert.stale", {
                      defaultValue: "suggestion predates the latest edit",
                    })}
                  </span>
                )}
              </div>
              {point.ai_review.comment && (
                <p className="mt-1 whitespace-pre-wrap text-xs leading-relaxed text-muted-foreground">
                  {point.ai_review.comment}
                </p>
              )}
              {(point.ai_review.verdict === "approve" &&
                point.review_status !== "approved") ||
              (point.ai_review.verdict === "reject" &&
                point.review_status !== "rejected") ? (
                <button
                  type="button"
                  onClick={() =>
                    point.ai_review!.verdict === "approve"
                      ? onApprove(point.id)
                      : onReject(point.id)
                  }
                  className="mt-1.5 inline-flex items-center gap-1 rounded-lg border border-border px-2.5 py-1 text-[11px] font-medium text-foreground hover:bg-muted"
                >
                  <Check className="h-3 w-3" aria-hidden />
                  {t("testpoint.expert.accept", {
                    defaultValue: "Accept suggestion",
                  })}
                </button>
              ) : null}
            </div>
          )}

          <div className="mt-3 flex items-center justify-end gap-2 border-t border-border pt-3">
            {point.review_status !== "approved" && (
              <button
                type="button"
                onClick={() => onApprove(point.id)}
                className="inline-flex items-center gap-1 rounded-lg bg-primary px-3 py-1.5 text-xs font-medium text-primary-foreground hover:brightness-95"
              >
                <Check className="h-3.5 w-3.5" aria-hidden />
                {t("testpoint.approve", { defaultValue: "Approve" })}
              </button>
            )}
            {point.review_status !== "rejected" && (
              <button
                type="button"
                onClick={() => onReject(point.id)}
                className="inline-flex items-center gap-1 rounded-lg border border-border px-3 py-1.5 text-xs text-muted-foreground hover:bg-muted hover:text-foreground"
              >
                <X className="h-3.5 w-3.5" aria-hidden />
                {t("testpoint.reject", { defaultValue: "Reject" })}
              </button>
            )}
            <button
              type="button"
              onClick={() => onEdit(point)}
              className="inline-flex items-center gap-1 rounded-lg border border-border px-3 py-1.5 text-xs text-muted-foreground hover:bg-muted hover:text-foreground"
            >
              <Pencil className="h-3.5 w-3.5" aria-hidden />
              {t("Edit", { defaultValue: "Edit" })}
            </button>
            <button
              type="button"
              onClick={() => onDelete(point.id)}
              className="inline-flex items-center gap-1 rounded-lg border border-border px-3 py-1.5 text-xs text-muted-foreground hover:bg-destructive/10 hover:text-destructive"
            >
              {t("Delete", { defaultValue: "Delete" })}
            </button>
          </div>
        </div>
      )}
    </article>
  );
}
