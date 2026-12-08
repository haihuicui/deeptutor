"use client";

import { useTranslation } from "react-i18next";

import { cn, Select } from "@/shared/ui";
import { PRIORITIES } from "@/lib/testcase-types";
import type { ConfigPatch, TestcaseFormConfig } from "./types";

export function CountPrioritySection({
  countAuto,
  count,
  priority,
  disabled,
  onPatch,
}: {
  countAuto: boolean;
  count: number;
  priority: TestcaseFormConfig["priority"];
  disabled?: boolean;
  onPatch: ConfigPatch;
}) {
  const { t } = useTranslation();
  return (
    <section className="grid grid-cols-2 gap-3">
      <div>
        <label className="mb-1.5 block text-sm font-medium text-foreground">
          {t("testcase.count", { defaultValue: "Count" })}
        </label>
        <div className="flex overflow-hidden rounded-xl border border-input">
          <button
            type="button"
            disabled={disabled}
            onClick={() => onPatch({ countAuto: true })}
            className={cn(
              "px-3 py-2 text-xs font-medium transition-colors",
              countAuto
                ? "bg-primary text-primary-foreground"
                : "bg-background text-muted-foreground hover:bg-muted",
            )}
          >
            {t("testcase.countAuto", { defaultValue: "Auto" })}
          </button>
          <button
            type="button"
            disabled={disabled}
            onClick={() => onPatch({ countAuto: false })}
            className={cn(
              "px-3 py-2 text-xs font-medium transition-colors",
              !countAuto
                ? "bg-primary text-primary-foreground"
                : "bg-background text-muted-foreground hover:bg-muted",
            )}
          >
            {t("testcase.countFixed", { defaultValue: "Fixed" })}
          </button>
          <input
            type="number"
            min={1}
            max={50}
            className={cn(
              "w-full border-0 border-l border-input bg-background px-3 py-2 text-sm text-foreground focus:outline-none focus:ring-2 focus:ring-ring",
              countAuto && "opacity-40",
            )}
            value={count}
            disabled={disabled || countAuto}
            onChange={(e) =>
              onPatch({
                count: Math.max(1, Math.min(50, Number(e.target.value) || 1)),
              })
            }
          />
        </div>
        {countAuto && (
          <p className="mt-1 text-[11px] text-muted-foreground">
            {t("testcase.countAutoHint", {
              defaultValue: "The AI decides the number of test points/cases based on source coverage.",
            })}
          </p>
        )}
      </div>
      <div>
        <label className="mb-1.5 block text-sm font-medium text-foreground">
          {t("testcase.priority", { defaultValue: "Priority Bias" })}
        </label>
        <Select
          aria-label={t("testcase.priority", { defaultValue: "Priority Bias" })}
          className="w-full"
          value={priority || "__all__"}
          disabled={disabled}
          onChange={(v) =>
            onPatch({ priority: (v === "__all__" ? "" : v) as TestcaseFormConfig["priority"] })
          }
          options={[
            {
              value: "__all__",
              label: t("testcase.priorityAuto", { defaultValue: "Auto-assign" }),
            },
            ...PRIORITIES.map((p) => ({ value: p, label: p })),
          ]}
        />
      </div>
    </section>
  );
}
