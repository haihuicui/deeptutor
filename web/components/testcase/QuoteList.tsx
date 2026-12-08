"use client";

import { useTranslation } from "react-i18next";

import { StatusChip } from "@/shared/ui";
import type { RequirementRef, SourceQuote } from "@/lib/testcase-types";

/**
 * A single renderable quote entry. Case-level `RequirementRef` extends the
 * point-level `SourceQuote`, so both arrays are accepted; the verified flag
 * lives at `verified` on case refs and at `match.verified` on point quotes.
 */
export type QuoteEntry = SourceQuote | RequirementRef;

interface QuoteListProps {
  quotes: QuoteEntry[];
  /**
   * Show the Verified/Unverified chip before each quote (case card and point
   * card do; the case detail drawer intentionally omits it). The state reads
   * the case-level `verified` flag first, then falls back to `match.verified`.
   */
  showVerifiedChip?: boolean;
  /** Localized heading above the list (may already embed the count). */
  heading?: string;
  /** Empty-state message; when omitted an empty list renders nothing. */
  emptyMessage?: string;
  className?: string;
}

/**
 * Shared "「quote」— source title p.page + verified chip" block, previously
 * triplicated across TestcaseCard, CaseDetailDrawer and PointCard.
 */
export function QuoteList({
  quotes,
  showVerifiedChip = false,
  heading,
  emptyMessage,
  className,
}: QuoteListProps) {
  const { t } = useTranslation();

  if (quotes.length === 0) {
    if (!emptyMessage) return null;
    return (
      <div className={className}>
        {heading && (
          <p className="mb-1 text-xs font-medium text-foreground">{heading}</p>
        )}
        <p className="text-xs text-muted-foreground">{emptyMessage}</p>
      </div>
    );
  }

  return (
    <div className={className}>
      {heading && (
        <p className="mb-1 text-xs font-medium text-foreground">{heading}</p>
      )}
      <ul className="space-y-1.5">
        {quotes.map((quote, index) => {
          const verified =
            (quote as RequirementRef).verified ?? quote.match?.verified;
          return (
            <li
              key={index}
              className="rounded-lg bg-muted/60 px-3 py-2 text-xs text-foreground"
            >
              {showVerifiedChip && (
                <span className="mr-1.5 inline-block align-middle">
                  {verified ? (
                    <StatusChip tone="success">
                      {t("testpoint.quoteVerified", { defaultValue: "Verified" })}
                    </StatusChip>
                  ) : (
                    <StatusChip tone="danger">
                      {t("testpoint.quoteUnverified", { defaultValue: "Unverified" })}
                    </StatusChip>
                  )}
                </span>
              )}
              「{quote.quote}」
              <span className="ml-1.5 text-muted-foreground">
                — {quote.source_title || t("testpoint.unknownSource", { defaultValue: "Source material" })}
                {quote.locator?.page != null &&
                  quote.locator.page !== "" &&
                  ` p.${quote.locator.page}`}
              </span>
            </li>
          );
        })}
      </ul>
    </div>
  );
}
