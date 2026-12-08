"use client";

import { useTranslation } from "react-i18next";

import { cn } from "@/shared/ui";
import type { CaseStep } from "@/lib/testcase-types";

interface StepsListProps {
  steps: CaseStep[];
  className?: string;
}

/**
 * Numbered action/expected step list, previously duplicated between
 * TestcaseCard and CaseDetailDrawer. Renders nothing for an empty list.
 */
export function StepsList({ steps, className }: StepsListProps) {
  const { t } = useTranslation();
  if (steps.length === 0) return null;

  return (
    <ol className={cn("space-y-2", className)}>
      {steps.map((step, i) => (
        <li key={i} className="grid grid-cols-[1.25rem_1fr] gap-2 text-sm">
          <span className="mt-0.5 flex h-5 w-5 items-center justify-center rounded-full bg-muted text-[11px] text-muted-foreground">
            {i + 1}
          </span>
          <div className="min-w-0">
            <p className="text-foreground">{step.action}</p>
            {step.expected && (
              <p className="mt-0.5 text-xs text-muted-foreground">
                <span className="font-medium text-success-foreground">
                  {t("testcase.expected", { defaultValue: "Expected" })}:
                </span>{" "}
                {step.expected}
              </p>
            )}
          </div>
        </li>
      ))}
    </ol>
  );
}
