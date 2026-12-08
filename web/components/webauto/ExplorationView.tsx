"use client";

/**
 * webauto/ExplorationView.tsx — renders one exploration record: the visited
 * pages (with screenshots when captured), the walked flows, and the run
 * summary. Read-only; generation actions live on the parent page.
 */
import { useState } from "react";
import { Camera, ChevronDown, ChevronRight, MousePointerClick } from "lucide-react";
import { useTranslation } from "react-i18next";

import { cn } from "@/shared/ui";
import RichMarkdownRenderer from "@/components/common/RichMarkdownRenderer";
import type { ExplorationRecord, ExplorationRun } from "@/lib/webauto-types";

export function ExplorationView({
  record,
  runId,
  summary,
}: {
  record: ExplorationRecord;
  runId: string;
  summary?: string;
}) {
  const { t } = useTranslation();
  const [openPages, setOpenPages] = useState<Set<number>>(new Set([0]));

  const togglePage = (index: number) =>
    setOpenPages((prev) => {
      const next = new Set(prev);
      if (next.has(index)) next.delete(index);
      else next.add(index);
      return next;
    });

  return (
    <div className="space-y-4">
      {summary && (
        <div className="rounded-md border border-border bg-muted/30 p-3">
          <RichMarkdownRenderer content={summary} variant="compact" />
        </div>
      )}

      {/* Pages */}
      <section>
        <h3 className="mb-2 text-sm font-medium">
          {t("webauto.explore.pages", { defaultValue: "Pages" })}{" "}
          <span className="text-muted-foreground">({record.pages.length})</span>
        </h3>
        <div className="space-y-2">
          {record.pages.map((page, index) => {
            const open = openPages.has(index);
            return (
              <div key={`${page.url}-${index}`} className="rounded-md border border-border">
                <button
                  type="button"
                  className="flex w-full items-center gap-2 px-3 py-2 text-left text-sm hover:bg-muted/40"
                  onClick={() => togglePage(index)}
                >
                  {open ? (
                    <ChevronDown className="h-4 w-4 shrink-0 text-muted-foreground" />
                  ) : (
                    <ChevronRight className="h-4 w-4 shrink-0 text-muted-foreground" />
                  )}
                  <span className="font-medium">{page.title || t("webauto.explore.untitled", { defaultValue: "(untitled)" })}</span>
                  <span className="truncate font-mono text-xs text-muted-foreground">{page.url}</span>
                  <span className="ml-auto shrink-0 text-xs text-muted-foreground">
                    {t("webauto.explore.elementCount", {
                      defaultValue: "{{count}} elements",
                      count: page.elements.length,
                    })}
                  </span>
                </button>
                {open && (
                  <div className="border-t border-border px-3 py-2">
                    {page.screenshot && runId && (
                      <a
                        href={`/api/webauto/runs/${encodeURIComponent(runId)}/shots/${encodeURIComponent(page.screenshot)}`}
                        target="_blank"
                        rel="noreferrer"
                        className="mb-2 inline-flex items-center gap-1 text-xs text-primary hover:underline"
                      >
                        <Camera className="h-3.5 w-3.5" />
                        {t("webauto.explore.screenshot", { defaultValue: "Screenshot" })}
                      </a>
                    )}
                    <ul className="max-h-64 space-y-1 overflow-y-auto text-xs">
                      {page.elements.map((element, eIndex) => (
                        <li key={eIndex} className="flex flex-wrap items-baseline gap-1.5">
                          <code className="rounded bg-muted px-1 py-0.5 text-[10px]">
                            {element.tag || element.role || "?"}
                          </code>
                          <span className="text-foreground">{element.name || element.text}</span>
                          {element.selector_candidates[0] && (
                            <code className="truncate font-mono text-[10px] text-muted-foreground">
                              {element.selector_candidates[0]}
                            </code>
                          )}
                        </li>
                      ))}
                      {page.elements.length === 0 && (
                        <li className="text-muted-foreground">
                          {t("webauto.explore.noElements", { defaultValue: "No interactive elements detected." })}
                        </li>
                      )}
                    </ul>
                  </div>
                )}
              </div>
            );
          })}
        </div>
      </section>

      {/* Flows */}
      {record.flows.length > 0 && (
        <section>
          <h3 className="mb-2 text-sm font-medium">
            {t("webauto.explore.flows", { defaultValue: "Flows" })}{" "}
            <span className="text-muted-foreground">({record.flows.length})</span>
          </h3>
          <div className="space-y-2">
            {record.flows.map((flow, index) => (
              <div key={index} className="rounded-md border border-border px-3 py-2">
                <p className="flex items-center gap-1.5 text-sm font-medium">
                  <MousePointerClick className="h-4 w-4 text-muted-foreground" />
                  {flow.name}
                </p>
                <ol className="mt-1.5 space-y-1 text-xs text-muted-foreground">
                  {flow.steps.map((step, sIndex) => (
                    <li key={sIndex} className="flex flex-wrap items-baseline gap-1">
                      <span className={cn("font-mono text-[10px] uppercase", "text-primary")}>
                        {step.action}
                      </span>
                      {step.selector && <code className="font-mono">{step.selector}</code>}
                      {step.value && <span>= {step.value}</span>}
                      {step.url_after && <span className="truncate">→ {step.url_after}</span>}
                    </li>
                  ))}
                </ol>
              </div>
            ))}
          </div>
        </section>
      )}
    </div>
  );
}

export function ExplorationRunList({
  runs,
  activeRunId,
  onSelect,
  onGenerate,
  generating,
}: {
  runs: ExplorationRun[];
  activeRunId: string;
  onSelect: (run: ExplorationRun) => void;
  onGenerate: (run: ExplorationRun) => void;
  generating: boolean;
}) {
  const { t } = useTranslation();
  if (runs.length === 0) return null;
  return (
    <section>
      <h3 className="mb-2 text-sm font-medium">
        {t("webauto.explore.history", { defaultValue: "Earlier explorations" })}
      </h3>
      <div className="space-y-1.5">
        {runs.map((run) => (
          <div
            key={run.id}
            className={cn(
              "flex items-center gap-2 rounded-md border px-3 py-2 text-sm",
              run.id === activeRunId ? "border-primary bg-primary/5" : "border-border",
            )}
          >
            <button type="button" className="min-w-0 flex-1 text-left" onClick={() => onSelect(run)}>
              <span className="block truncate font-mono text-xs">{run.target_url}</span>
              <span className="block text-xs text-muted-foreground">
                {new Date(run.created_at * 1000).toLocaleString()} · {run.backend} ·{" "}
                <span
                  className={cn(
                    run.status === "explored" && "text-green-600",
                    run.status === "failed" && "text-destructive",
                  )}
                >
                  {run.status}
                </span>
              </span>
            </button>
            {run.status !== "failed" && run.status !== "running" && (
              <button
                type="button"
                disabled={generating}
                className="shrink-0 rounded border border-border px-2 py-1 text-xs hover:bg-muted disabled:opacity-50"
                onClick={() => onGenerate(run)}
              >
                {t("webauto.explore.generateFrom", { defaultValue: "Generate scripts" })}
              </button>
            )}
          </div>
        ))}
      </div>
    </section>
  );
}
