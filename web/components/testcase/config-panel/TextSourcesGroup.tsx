"use client";

import { useTranslation } from "react-i18next";

import { cn, FORM_INPUT_CLASS } from "@/shared/ui";
import { SourceGroup } from "./shared";
import type { ConfigPatch } from "./types";

export function TextSourcesGroup({
  requirementText,
  openapiText,
  existingCasesText,
  disabled,
  onPatch,
}: {
  requirementText: string;
  openapiText: string;
  existingCasesText: string;
  disabled?: boolean;
  onPatch: ConfigPatch;
}) {
  const { t } = useTranslation();
  return (
    <SourceGroup
      title={t("testcase.sourceGroup.text", { defaultValue: "Pasted Text" })}
      count={
        (requirementText.trim() ? 1 : 0) +
        (openapiText.trim() ? 1 : 0) +
        (existingCasesText.trim() ? 1 : 0)
      }
      defaultOpen
    >
    <div>
      <label className="mb-1 block text-xs font-medium text-muted-foreground">
        {t("testcase.source.requirement", { defaultValue: "Requirements Document" })}
      </label>
      <textarea
        className={cn(FORM_INPUT_CLASS, "min-h-16 resize-y")}
        placeholder={t("testcase.requirementPlaceholder", {
          defaultValue: "Paste requirements excerpts (feature descriptions, acceptance criteria, user stories)…",
        })}
        value={requirementText}
        disabled={disabled}
        onChange={(e) => onPatch({ requirementText: e.target.value })}
      />
    </div>
    <div>
      <label className="mb-1 block text-xs font-medium text-muted-foreground">
        {t("testcase.source.openapi", { defaultValue: "API Spec (OpenAPI)" })}
      </label>
      <textarea
        className={cn(FORM_INPUT_CLASS, "min-h-16 resize-y font-mono text-xs")}
        placeholder={t("testcase.openapiPlaceholder", {
          defaultValue: "Paste an OpenAPI / Swagger document (JSON or YAML)…",
        })}
        value={openapiText}
        disabled={disabled}
        onChange={(e) => onPatch({ openapiText: e.target.value })}
      />
    </div>
    <div>
      <label className="mb-1 block text-xs font-medium text-muted-foreground">
        {t("testcase.source.existing", { defaultValue: "Existing Cases" })}
      </label>
      <textarea
        className={cn(FORM_INPUT_CLASS, "min-h-16 resize-y")}
        placeholder={t("testcase.existingPlaceholder", {
          defaultValue: "Paste existing team cases; new cases will follow the same format and granularity…",
        })}
        value={existingCasesText}
        disabled={disabled}
        onChange={(e) => onPatch({ existingCasesText: e.target.value })}
      />
    </div>
    </SourceGroup>
  );
}
