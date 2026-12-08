"use client";

/**
 * test-points/PointDialogs.tsx — the shared point form fields plus the edit
 * and add dialogs for a single test point (manual create / human edit with
 * optional extra source quote).
 */
import { useState } from "react";
import { Loader2 } from "lucide-react";
import { useTranslation } from "react-i18next";

import { Button, cn, Dialog, FILTER_INPUT_CLASS, InlineAlert, Select } from "@/shared/ui";
import { createPoint, updatePoint } from "@/lib/testcase-api";
import {
  PRIORITIES,
  TEST_CATEGORIES,
  type TestPoint,
  type TestScenario,
} from "@/lib/testcase-types";

export function PointFormFields({
  value,
  onChange,
  scenarios,
}: {
  value: {
    title: string;
    intent: string;
    module: string;
    test_category: string;
    priority_suggested: string;
    scenario_id: number | null;
  };
  onChange: (next: Partial<typeof value>) => void;
  scenarios: TestScenario[];
}) {
  const { t } = useTranslation();
  return (
    <div className="space-y-3">
      <div>
        <label className="mb-1 block text-xs font-medium text-muted-foreground">
          {t("testpoint.field.title", { defaultValue: "Title" })}
        </label>
        <input
          className={cn(FILTER_INPUT_CLASS, "w-full")}
          value={value.title}
          onChange={(e) => onChange({ title: e.target.value })}
        />
      </div>
      <div>
        <label className="mb-1 block text-xs font-medium text-muted-foreground">
          {t("testpoint.field.intent", { defaultValue: "Test intent" })}
        </label>
        <textarea
          className={cn(FILTER_INPUT_CLASS, "min-h-16 w-full resize-y")}
          value={value.intent}
          onChange={(e) => onChange({ intent: e.target.value })}
        />
      </div>
      <div className="grid grid-cols-2 gap-3">
        <div>
          <label className="mb-1 block text-xs font-medium text-muted-foreground">
            {t("testpoint.field.module", { defaultValue: "Module" })}
          </label>
          <input
            className={cn(FILTER_INPUT_CLASS, "w-full")}
            value={value.module}
            onChange={(e) => onChange({ module: e.target.value })}
          />
        </div>
        <div>
          <label className="mb-1 block text-xs font-medium text-muted-foreground">
            {t("testpoint.field.scenario", { defaultValue: "Scenario" })}
          </label>
          <Select
            aria-label={t("testpoint.field.scenario", { defaultValue: "Scenario" })}
            className="w-full"
            value={value.scenario_id === null ? "__all__" : String(value.scenario_id)}
            onChange={(v) =>
              onChange({ scenario_id: v === "__all__" ? null : Number(v) })
            }
            options={[
              {
                value: "__all__",
                label: t("testpoint.unscoped", { defaultValue: "Cross-scenario / General" }),
              },
              ...scenarios.map((scenario) => ({
                value: String(scenario.id),
                label: scenario.name,
              })),
            ]}
          />
        </div>
        <div>
          <label className="mb-1 block text-xs font-medium text-muted-foreground">
            {t("testpoint.field.category", { defaultValue: "Test category" })}
          </label>
          <Select
            aria-label={t("testpoint.field.category", { defaultValue: "Test category" })}
            className="w-full"
            value={value.test_category}
            onChange={(v) => onChange({ test_category: v })}
            options={TEST_CATEGORIES.map((category) => ({
              value: category,
              label: t(`testcase.category.${category}`, { defaultValue: category }),
            }))}
          />
        </div>
        <div>
          <label className="mb-1 block text-xs font-medium text-muted-foreground">
            {t("testpoint.field.priority", { defaultValue: "Priority" })}
          </label>
          <Select
            aria-label={t("testpoint.field.priority", { defaultValue: "Priority" })}
            className="w-full"
            value={value.priority_suggested}
            onChange={(v) => onChange({ priority_suggested: v })}
            options={PRIORITIES.map((priority) => ({ value: priority, label: priority }))}
          />
        </div>
      </div>
    </div>
  );
}

export function PointEditDialog({
  point,
  scenarios,
  onClose,
  onSaved,
}: {
  point: TestPoint;
  scenarios: TestScenario[];
  onClose: () => void;
  onSaved: () => Promise<void>;
}) {
  const { t } = useTranslation();
  const [form, setForm] = useState({
    title: point.title,
    intent: point.intent,
    module: point.module,
    test_category: point.test_category,
    priority_suggested: point.priority_suggested,
    scenario_id: point.scenario_id,
  });
  const [quoteText, setQuoteText] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");

  const save = async () => {
    setBusy(true);
    setError("");
    try {
      const source_quotes = quoteText.trim()
        ? [
            ...point.source_quotes,
            {
              quote: quoteText.trim(),
              source_kind: "manual",
              source_title: t("testpoint.manualQuote", { defaultValue: "Manually added" }),
              locator: {},
              match: { verified: true, method: "manual", score: 1 },
            },
          ]
        : undefined;
      await updatePoint(point.id, {
        title: form.title,
        intent: form.intent,
        module: form.module,
        test_category: form.test_category,
        priority_suggested: form.priority_suggested,
        scenario_id: form.scenario_id,
        source_quotes,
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
      title={t("testpoint.editTitle", { defaultValue: "Edit test point" })}
      onClose={onClose}
      size="lg"
      footer={
        <>
          <Button variant="secondary" onClick={onClose}>
            {t("Cancel", { defaultValue: "Cancel" })}
          </Button>
          <Button onClick={() => void save()} disabled={busy || !form.title.trim()}>
            {busy ? <Loader2 className="h-4 w-4 animate-spin" /> : t("Save", { defaultValue: "Save" })}
          </Button>
        </>
      }
    >
      <div className="space-y-3">
        {point.origin && (
          <InlineAlert tone="info">
            {t("testpoint.editOriginNote", {
              defaultValue: "This point has been manually edited before; saving again keeps the original AI version for comparison.",
            })}
          </InlineAlert>
        )}
        <PointFormFields
          value={form}
          onChange={(next) => setForm((cur) => ({ ...cur, ...next }))}
          scenarios={scenarios}
        />
        <div>
          <label className="mb-1 block text-xs font-medium text-muted-foreground">
            {t("testpoint.field.addQuote", { defaultValue: "Add a source quote (optional; paste the original text verbatim)" })}
          </label>
          <textarea
            className={cn(FILTER_INPUT_CLASS, "min-h-14 w-full resize-y")}
            value={quoteText}
            onChange={(e) => setQuoteText(e.target.value)}
          />
        </div>
        {error && <InlineAlert tone="danger">{error}</InlineAlert>}
      </div>
    </Dialog>
  );
}

export function PointAddDialog({
  batchId,
  scenarios,
  onClose,
  onSaved,
}: {
  batchId: string;
  scenarios: TestScenario[];
  onClose: () => void;
  onSaved: () => Promise<void>;
}) {
  const { t } = useTranslation();
  const [form, setForm] = useState({
    title: "",
    intent: "",
    module: "",
    test_category: "functional" as string,
    priority_suggested: "P1",
    scenario_id: null as number | null,
  });
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");

  const save = async () => {
    setBusy(true);
    setError("");
    try {
      await createPoint({
        batch_id: batchId,
        ...form,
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
      title={t("testpoint.addTitle", { defaultValue: "Add test point" })}
      onClose={onClose}
      size="lg"
      footer={
        <>
          <Button variant="secondary" onClick={onClose}>
            {t("Cancel", { defaultValue: "Cancel" })}
          </Button>
          <Button onClick={() => void save()} disabled={busy || !form.title.trim()}>
            {busy ? <Loader2 className="h-4 w-4 animate-spin" /> : t("Save", { defaultValue: "Save" })}
          </Button>
        </>
      }
    >
      <div className="space-y-3">
        <PointFormFields
          value={form}
          onChange={(next) => setForm((cur) => ({ ...cur, ...next }))}
          scenarios={scenarios}
        />
        {error && <InlineAlert tone="danger">{error}</InlineAlert>}
      </div>
    </Dialog>
  );
}
