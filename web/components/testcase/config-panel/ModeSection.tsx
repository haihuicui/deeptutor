"use client";

import { useTranslation } from "react-i18next";

import { cn } from "@/shared/ui";
import type { ConfigPatch, TestcaseFormConfig } from "./types";

export function ModeSection({
  mode,
  disabled,
  onPatch,
}: {
  mode: TestcaseFormConfig["mode"];
  disabled?: boolean;
  onPatch: ConfigPatch;
}) {
  const { t } = useTranslation();
  return (
    <section>
      <p className="mb-1.5 text-sm font-medium text-foreground">
        {t("testcase.mode", { defaultValue: "Generation Mode" })}
      </p>
      <div className="grid grid-cols-1 gap-2">
        {(
          [
            {
              key: "review",
              label: t("testcase.mode.review", { defaultValue: "Extract test points for my review first" }),
              hint: t("testcase.mode.reviewHint", {
                defaultValue: "Recommended: test points come with source quotes and are editable — higher quality and traceable.",
              }),
            },
            {
              key: "direct",
              label: t("testcase.mode.direct", { defaultValue: "Generate cases directly" }),
              hint: t("testcase.mode.directHint", {
                defaultValue: "One-click end to end; test points are auto-approved (the traceability chain is still kept).",
              }),
            },
          ] as const
        ).map((option) => {
          const active = mode === option.key;
          return (
            <button
              key={option.key}
              type="button"
              disabled={disabled}
              onClick={() => onPatch({ mode: option.key })}
              className={cn(
                "rounded-xl border px-3 py-2 text-left transition-colors",
                active
                  ? "border-primary bg-primary/5"
                  : "border-border bg-background hover:bg-muted",
              )}
            >
              <span
                className={cn(
                  "text-xs font-medium",
                  active ? "text-primary" : "text-foreground",
                )}
              >
                {option.label}
              </span>
              <span className="mt-0.5 block text-[11px] text-muted-foreground">
                {option.hint}
              </span>
            </button>
          );
        })}
      </div>
    </section>
  );
}
