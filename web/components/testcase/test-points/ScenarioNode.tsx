"use client";

/**
 * test-points/ScenarioNode.tsx — one row in the scenario tree (left sidebar):
 * name + flow kind + point count, with a hover-revealed delete button.
 */
import { Trash2 } from "lucide-react";
import { useTranslation } from "react-i18next";

import { cn } from "@/shared/ui";
import { type TestScenario } from "@/lib/testcase-types";

export function ScenarioNode({
  scenario,
  count,
  active,
  onClick,
  onDelete,
}: {
  scenario: TestScenario;
  count: number;
  active: boolean;
  onClick: () => void;
  onDelete: (scenario: TestScenario) => void;
}) {
  const { t } = useTranslation();
  return (
    <div
      className={cn(
        "group flex w-full items-start gap-1 rounded-xl px-1 py-0.5 transition-colors",
        active ? "bg-primary/10" : "hover:bg-muted",
      )}
    >
      <button
        type="button"
        onClick={onClick}
        className={cn(
          "flex min-w-0 flex-1 items-start justify-between gap-2 rounded-lg px-2 py-1.5 text-left text-sm transition-colors",
          active ? "font-medium text-primary" : "text-foreground",
        )}
        title={scenario.main_flow}
      >
        <span className="min-w-0">
          <span className="block truncate">{scenario.name}</span>
          <span className="text-[10px] text-muted-foreground">
            {t(`testpoint.flow.${scenario.flow_kind}`, { defaultValue: scenario.flow_kind })}
            {scenario.module ? ` · ${scenario.module}` : ""}
          </span>
        </span>
        <span className="shrink-0 text-xs text-muted-foreground">{count}</span>
      </button>
      <button
        type="button"
        onClick={(e) => {
          e.stopPropagation();
          onDelete(scenario);
        }}
        className="mt-1.5 shrink-0 rounded-lg p-1 text-muted-foreground/0 transition-colors group-hover:text-muted-foreground hover:bg-destructive/10 hover:!text-destructive"
        aria-label={t("testpoint.deleteScenario", { defaultValue: "Delete scenario" })}
        title={t("testpoint.deleteScenario", { defaultValue: "Delete scenario" })}
      >
        <Trash2 className="h-3.5 w-3.5" aria-hidden />
      </button>
    </div>
  );
}
