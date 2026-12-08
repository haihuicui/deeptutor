"use client";

import { useTranslation } from "react-i18next";

import { cn } from "@/shared/ui";
import { CASE_TYPES, type TestCaseType } from "@/lib/testcase-types";
import type { ConfigPatch } from "./types";

const TYPE_KEYS: TestCaseType[] = [...CASE_TYPES];

export function TypeMixSection({
  caseTypes,
  disabled,
  onPatch,
}: {
  caseTypes: TestCaseType[];
  disabled?: boolean;
  onPatch: ConfigPatch;
}) {
  const { t } = useTranslation();

  const toggleType = (type: TestCaseType) => {
    const has = caseTypes.includes(type);
    const next = has
      ? caseTypes.filter((item) => item !== type)
      : [...caseTypes, type];
    onPatch({ caseTypes: next, perTypeCounts: {} });
  };

  return (
    <section>
      <p className="mb-2 text-sm font-medium text-foreground">
        {t("testcase.typeMix", { defaultValue: "Case Types" })}
      </p>
      <div className="flex flex-wrap gap-1.5">
        {TYPE_KEYS.map((type) => {
          const active = caseTypes.includes(type);
          return (
            <button
              key={type}
              type="button"
              disabled={disabled}
              onClick={() => toggleType(type)}
              className={cn(
                "rounded-full border px-3 py-1.5 text-xs font-medium transition-colors",
                active
                  ? "border-primary bg-primary text-primary-foreground"
                  : "border-border bg-background text-muted-foreground hover:bg-muted hover:text-foreground",
              )}
            >
              {t(`testcase.type.${type}`, { defaultValue: type })}
            </button>
          );
        })}
      </div>
    </section>
  );
}
