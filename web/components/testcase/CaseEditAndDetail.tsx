"use client";

import { useState } from "react";
import Link from "next/link";
import { Loader2, Plus, Trash2, X } from "lucide-react";
import { useTranslation } from "react-i18next";

import { Button, cn, Dialog, FORM_INPUT_CLASS, InlineAlert, Select, StatusChip } from "@/shared/ui";
import { QuoteList } from "@/components/testcase/QuoteList";
import { StepsList } from "@/components/testcase/StepsList";
import { updateCase } from "@/lib/testcase-api";
import {
  PRIORITY_TONE,
  TEST_CATEGORIES,
  type CasePriority,
  type CaseStep,
  type TestCase,
  type TestCategory,
} from "@/lib/testcase-types";

/**
 * Full case editor — title / module / channel / priority / preconditions /
 * editable step table / requirement note.
 */
export function CaseEditDialog({
  testCase,
  onClose,
  onSaved,
}: {
  testCase: TestCase;
  onClose: () => void;
  onSaved: () => Promise<void>;
}) {
  const { t } = useTranslation();
  const [title, setTitle] = useState(testCase.title);
  const [module, setModule] = useState(testCase.module);
  const [category, setCategory] = useState(
    testCase.test_category || "functional",
  );
  const [priority, setPriority] = useState(testCase.priority);
  const [preconditions, setPreconditions] = useState(testCase.preconditions);
  const [steps, setSteps] = useState<CaseStep[]>(
    Array.isArray(testCase.steps) ? [...testCase.steps] : [],
  );
  const [requirementRef, setRequirementRef] = useState(testCase.requirement_ref);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");

  const patchStep = (index: number, patch: Partial<CaseStep>) =>
    setSteps((prev) =>
      prev.map((step, i) => (i === index ? { ...step, ...patch } : step)),
    );

  const save = async () => {
    if (typeof testCase.id !== "number") return;
    setBusy(true);
    setError("");
    try {
      await updateCase(testCase.id, {
        title: title.trim(),
        module: module.trim(),
        test_category: category,
        priority,
        preconditions: preconditions.trim(),
        steps: steps.filter((s) => s.action.trim() || s.expected.trim()),
        requirement_ref: requirementRef.trim(),
      });
      await onSaved();
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err));
    } finally {
      setBusy(false);
    }
  };

  return (
    <Dialog
      open
      size="xl"
      title={t("testcase.editTitle", { defaultValue: "Edit Case" })}
      onClose={onClose}
      footer={
        <>
          <Button variant="secondary" onClick={onClose}>
            {t("Cancel", { defaultValue: "Cancel" })}
          </Button>
          <Button disabled={busy || !title.trim()} onClick={() => void save()}>
            {busy ? (
              <Loader2 className="h-4 w-4 animate-spin" />
            ) : (
              t("Save", { defaultValue: "Save" })
            )}
          </Button>
        </>
      }
    >
      <div className="max-h-[65vh] space-y-3 overflow-y-auto pr-1">
        <div>
          <label className="mb-1 block text-xs font-medium text-muted-foreground">
            {t("testcase.export.title", { defaultValue: "Title" })}
          </label>
          <input className={FORM_INPUT_CLASS} value={title} onChange={(e) => setTitle(e.target.value)} />
        </div>
        <div className="grid grid-cols-3 gap-3">
          <div>
            <label className="mb-1 block text-xs font-medium text-muted-foreground">
              {t("testcase.export.module", { defaultValue: "Module" })}
            </label>
            <input className={FORM_INPUT_CLASS} value={module} onChange={(e) => setModule(e.target.value)} />
          </div>
          <div>
            <label className="mb-1 block text-xs font-medium text-muted-foreground">
              {t("testcase.export.category", { defaultValue: "Test Category" })}
            </label>
            <Select
              aria-label={t("testcase.export.category", { defaultValue: "Test Category" })}
              className="w-full"
              value={category}
              onChange={setCategory}
              options={TEST_CATEGORIES.map((c) => ({
                value: c,
                label: t(`testcase.category.${c}`, { defaultValue: c }),
              }))}
            />
          </div>
          <div>
            <label className="mb-1 block text-xs font-medium text-muted-foreground">
              {t("testcase.export.priority", { defaultValue: "Priority" })}
            </label>
            <Select
              aria-label={t("testcase.export.priority", { defaultValue: "Priority" })}
              className="w-full"
              value={priority}
              onChange={setPriority}
              options={["P0", "P1", "P2", "P3"].map((p) => ({ value: p, label: p }))}
            />
          </div>
        </div>
        <div>
          <label className="mb-1 block text-xs font-medium text-muted-foreground">
            {t("testcase.preconditions", { defaultValue: "Preconditions" })}
          </label>
          <textarea
            className={cn(FORM_INPUT_CLASS, "min-h-14 resize-y")}
            value={preconditions}
            onChange={(e) => setPreconditions(e.target.value)}
          />
        </div>
        <div>
          <div className="mb-1 flex items-center justify-between">
            <label className="text-xs font-medium text-muted-foreground">
              {t("testcase.export.steps", { defaultValue: "Steps" })}
            </label>
            <Button
              size="sm"
              variant="secondary"
              icon={<Plus className="h-3.5 w-3.5" />}
              onClick={() => setSteps((prev) => [...prev, { action: "", expected: "" }])}
            >
              {t("testcase.addStep", { defaultValue: "Add Step" })}
            </Button>
          </div>
          <div className="space-y-2">
            {steps.map((step, index) => (
              <div key={index} className="flex items-start gap-2">
                <span className="mt-2 flex h-5 w-5 shrink-0 items-center justify-center rounded-full bg-muted text-[11px] text-muted-foreground">
                  {index + 1}
                </span>
                <textarea
                  className={cn(FORM_INPUT_CLASS, "min-h-10 flex-1 resize-y")}
                  placeholder={t("testcase.stepAction", { defaultValue: "Action" })}
                  value={step.action}
                  onChange={(e) => patchStep(index, { action: e.target.value })}
                />
                <textarea
                  className={cn(FORM_INPUT_CLASS, "min-h-10 flex-1 resize-y")}
                  placeholder={t("testcase.expected", { defaultValue: "Expected" })}
                  value={step.expected}
                  onChange={(e) => patchStep(index, { expected: e.target.value })}
                />
                <button
                  type="button"
                  onClick={() => setSteps((prev) => prev.filter((_, i) => i !== index))}
                  className="mt-2 rounded-lg p-1 text-muted-foreground hover:bg-destructive/10 hover:text-destructive"
                  aria-label={t("Delete", { defaultValue: "Delete" })}
                >
                  <Trash2 className="h-3.5 w-3.5" aria-hidden />
                </button>
              </div>
            ))}
          </div>
        </div>
        <div>
          <label className="mb-1 block text-xs font-medium text-muted-foreground">
            {t("testcase.requirementRef", { defaultValue: "Linked Requirement" })}
          </label>
          <input
            className={FORM_INPUT_CLASS}
            value={requirementRef}
            onChange={(e) => setRequirementRef(e.target.value)}
          />
        </div>
        {error && <InlineAlert tone="danger">{error}</InlineAlert>}
      </div>
    </Dialog>
  );
}

/**
 * Right-side detail drawer: full case plus its traceability chain (linked
 * test points with deep links, verified source quotes) and lifecycle meta.
 */
export function CaseDetailDrawer({
  testCase,
  onClose,
}: {
  testCase: TestCase;
  onClose: () => void;
}) {
  const { t } = useTranslation();
  const steps = Array.isArray(testCase.steps) ? testCase.steps : [];
  const refs = Array.isArray(testCase.requirement_refs) ? testCase.requirement_refs : [];
  const points = Array.isArray(testCase.test_points) ? testCase.test_points : [];

  return (
    <div className="fixed inset-0 z-40 flex justify-end" role="dialog" aria-modal="true">
      <button
        type="button"
        className="absolute inset-0 bg-black/30"
        onClick={onClose}
        aria-label={t("Close", { defaultValue: "Close" })}
      />
      <aside className="relative flex h-full w-full max-w-xl flex-col border-l border-border bg-card shadow-2xl">
        <header className="flex items-start gap-3 border-b border-border px-5 py-4">
          <div className="min-w-0 flex-1">
            <h2 className="text-sm font-semibold leading-snug text-foreground">
              {testCase.title}
            </h2>
            <div className="mt-1.5 flex flex-wrap items-center gap-1.5 text-xs">
              <StatusChip tone={PRIORITY_TONE[testCase.priority as CasePriority] ?? "neutral"}>
                {testCase.priority}
              </StatusChip>
              {testCase.test_category && (
                <StatusChip tone="neutral">
                  {t(`testcase.category.${testCase.test_category}`, {
                    defaultValue: testCase.test_category,
                  })}
                </StatusChip>
              )}
              {testCase.module && (
                <span className="text-muted-foreground">{testCase.module}</span>
              )}
            </div>
          </div>
          <button
            type="button"
            onClick={onClose}
            className="rounded-lg p-1.5 text-muted-foreground hover:bg-muted hover:text-foreground"
            aria-label={t("Close", { defaultValue: "Close" })}
          >
            <X className="h-4 w-4" aria-hidden />
          </button>
        </header>

        <div className="min-h-0 flex-1 space-y-4 overflow-y-auto px-5 py-4">
          {testCase.preconditions && (
            <section>
              <p className="mb-1 text-xs font-medium text-foreground">
                {t("testcase.preconditions", { defaultValue: "Preconditions" })}
              </p>
              <p className="text-xs text-muted-foreground">{testCase.preconditions}</p>
            </section>
          )}
          {steps.length > 0 && (
            <section>
              <p className="mb-1.5 text-xs font-medium text-foreground">
                {t("testcase.export.steps", { defaultValue: "Steps" })}
              </p>
              <StepsList steps={steps} />
            </section>
          )}
          {points.length > 0 && (
            <section>
              <p className="mb-1.5 text-xs font-medium text-foreground">
                {t("testcase.linkedPoints", {
                  defaultValue: "Test Points ({{count}})",
                  count: points.length,
                })}
              </p>
              <ul className="space-y-1">
                {points.map((point) => (
                  <li key={point.id} className="text-xs">
                    <Link
                      href={`/test-points?batch=${encodeURIComponent(point.batch_id)}&point=${point.id}`}
                      className="text-primary hover:underline"
                    >
                      {point.title}
                    </Link>
                    {point.intent && (
                      <span className="ml-1.5 text-muted-foreground">— {point.intent}</span>
                    )}
                  </li>
                ))}
              </ul>
            </section>
          )}
          {refs.length > 0 && (
            <section>
              <QuoteList
                quotes={refs}
                heading={t("testcase.requirementRefs", {
                  defaultValue: "Source Quotes ({{count}})",
                  count: refs.length,
                })}
              />
            </section>
          )}
          <section className="border-t border-border pt-3 text-[11px] text-muted-foreground">
            {t("testcase.detailMeta", {
              defaultValue: "Batch {{batch}} · Created {{time}}",
              batch: testCase.batch_id || "—",
              time: testCase.created_at
                ? new Date(testCase.created_at * 1000).toLocaleString()
                : "—",
            })}
          </section>
        </div>
      </aside>
    </div>
  );
}
