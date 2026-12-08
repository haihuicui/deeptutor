"use client";

import { MessageSquareText } from "lucide-react";
import { useTranslation } from "react-i18next";

import { cn, FORM_INPUT_CLASS } from "@/shared/ui";
import type { ConfigPatch } from "./types";

export function ObjectiveSection({
  objective,
  disabled,
  onPatch,
}: {
  objective: string;
  disabled?: boolean;
  onPatch: ConfigPatch;
}) {
  const { t } = useTranslation();
  return (
    <section>
      <label className="mb-1.5 flex items-center gap-1.5 text-sm font-medium text-foreground">
        <MessageSquareText className="h-4 w-4 text-muted-foreground" aria-hidden />
        {t("testcase.objective", { defaultValue: "Test Objective" })}
      </label>
      <textarea
        className={cn(FORM_INPUT_CLASS, "min-h-20 resize-y")}
        placeholder={t("testcase.objectivePlaceholder", {
          defaultValue: "e.g. Design test cases for the login and checkout flows of an e-commerce app…",
        })}
        value={objective}
        disabled={disabled}
        onChange={(e) => onPatch({ objective: e.target.value })}
      />
      {!objective.trim() && (
        <div className="mt-1.5 flex flex-wrap gap-1.5">
          {[
            t("testcase.example1", {
              defaultValue: "Design test cases for the login and checkout flows of an e-commerce app",
            }),
            t("testcase.example2", {
              defaultValue: "Design contract and exception tests for the payment API",
            }),
            t("testcase.example3", {
              defaultValue: "Extract account-security test points from the requirements document",
            }),
          ].map((example) => (
            <button
              key={example}
              type="button"
              disabled={disabled}
              onClick={() => onPatch({ objective: example })}
              className="rounded-full border border-border bg-background px-2.5 py-1 text-[11px] text-muted-foreground transition-colors hover:bg-muted hover:text-foreground disabled:opacity-50"
            >
              {example}
            </button>
          ))}
        </div>
      )}
    </section>
  );
}
