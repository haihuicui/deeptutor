"use client";

/**
 * test-points/CoverageTable.tsx — the scenario × category coverage matrix
 * rendered below the point list, with a collapsible header and gap markers.
 *
 * Gap semantics: a category column is "in scope" only when the batch already
 * contains at least one point of that category (the analysis or the user
 * considered it relevant). Out-of-scope columns render dimmed with "·" —
 * flagging 性能/安全 gaps for a purely functional login analysis is noise.
 */
import { ChevronDown, HelpCircle } from "lucide-react";
import { useTranslation } from "react-i18next";

import { cn, Tooltip } from "@/shared/ui";
import { TEST_CATEGORIES, type CoverageMatrix } from "@/lib/testcase-types";

export function CoverageTable({
  coverage,
  collapsed,
  onToggleCollapsed,
}: {
  coverage: CoverageMatrix;
  collapsed: boolean;
  onToggleCollapsed: () => void;
}) {
  const { t } = useTranslation();
  const gapKeys = new Set(coverage.gaps.map((g) => `${g.scenario_id}:${g.test_category}`));
  const inScope = new Set(
    coverage.categories_in_scope && coverage.categories_in_scope.length
      ? coverage.categories_in_scope
      : TEST_CATEGORIES,
  );
  return (
    <div className="rounded-2xl border border-border bg-card p-4">
      <div className="flex items-center">
        <p className="text-sm font-medium text-foreground">
          {t("testpoint.coverage", { defaultValue: "Coverage matrix (scenario × category)" })}
          <span className="ml-2 text-xs font-normal text-muted-foreground">
            {t("testpoint.coverageGaps", {
              defaultValue: "{{count}} gaps",
              count: coverage.gaps.length,
            })}
          </span>
        </p>
        <Tooltip
          label={t("testpoint.coverageHelp", {
            defaultValue:
              "Rows = business scenarios, columns = test categories. The number is the test point count for that scenario and category. A column counts as in-scope only when the batch already has points of that category; within scope, ! marks a scenario with no points of that category (a real gap to fill). Dimmed columns are out of scope for this batch.",
          })}
          side="left"
        >
          <button
            type="button"
            className="ml-1.5 rounded-full p-0.5 text-muted-foreground/70 hover:text-foreground"
            aria-label={t("testpoint.coverageHelpLabel", { defaultValue: "About the coverage matrix" })}
          >
            <HelpCircle className="h-3.5 w-3.5" aria-hidden />
          </button>
        </Tooltip>
        <button
          type="button"
          onClick={onToggleCollapsed}
          className="ml-auto rounded-lg p-1 text-muted-foreground hover:bg-muted hover:text-foreground"
          aria-label={
            collapsed
              ? t("testpoint.expandCoverage", { defaultValue: "Expand coverage matrix" })
              : t("testpoint.collapseCoverage", { defaultValue: "Collapse coverage matrix" })
          }
          title={
            collapsed
              ? t("testpoint.expandCoverage", { defaultValue: "Expand coverage matrix" })
              : t("testpoint.collapseCoverage", { defaultValue: "Collapse coverage matrix" })
          }
        >
          <ChevronDown
            className={cn("h-4 w-4 transition-transform", collapsed && "-rotate-90")}
            aria-hidden
          />
        </button>
      </div>
      {!collapsed && (
        <div className="mt-3 overflow-x-auto">
          <table className="w-full text-xs">
          <thead>
            <tr className="text-left text-muted-foreground">
              <th className="pb-2 pr-3 font-medium">
                {t("testpoint.scenario", { defaultValue: "Scenario" })}
              </th>
              {TEST_CATEGORIES.map((category) => (
                <th
                  key={category}
                  className={cn(
                    "pb-2 pr-3 font-medium",
                    !inScope.has(category) && "opacity-40",
                  )}
                  title={
                    inScope.has(category)
                      ? undefined
                      : t("testpoint.categoryOutOfScope", {
                          defaultValue: "本批次未涉及该类别,不计缺口",
                        })
                  }
                >
                  {t(`testcase.category.${category}`, { defaultValue: category })}
                </th>
              ))}
            </tr>
          </thead>
          <tbody>
            {coverage.matrix.map((row) => (
              <tr key={row.scenario_id} className="border-t border-border/60">
                <td className="max-w-56 truncate py-2 pr-3 text-foreground" title={row.scenario_name}>
                  {row.scenario_name}
                </td>
                {TEST_CATEGORIES.map((category) => {
                  const count = row.cells[category] ?? 0;
                  const isGap = gapKeys.has(`${row.scenario_id}:${category}`);
                  const scoped = inScope.has(category);
                  return (
                    <td key={category} className="py-2 pr-3">
                      <span
                        className={cn(
                          "inline-flex h-6 min-w-6 items-center justify-center rounded-md px-1.5",
                          count > 0
                            ? "bg-success/15 text-success-foreground"
                            : isGap
                              ? "bg-warning/15 text-warning-foreground"
                              : "text-muted-foreground/40",
                        )}
                      >
                        {count > 0 ? count : isGap ? "!" : scoped ? "—" : "·"}
                      </span>
                    </td>
                  );
                })}
              </tr>
            ))}
          </tbody>
          </table>
        </div>
      )}
    </div>
  );
}
