"use client";

import type { TFunction } from "i18next";
import type { TestCase } from "@/lib/testcase-types";

function stepsText(cases: TestCase[], field: "action" | "expected"): string[] {
  return cases.map((c) =>
    (Array.isArray(c.steps) ? c.steps : [])
      .map((step, i) => `${i + 1}. ${step[field]}`)
      .join("\n"),
  );
}

/** Canonical export table — shared by the CSV and Excel exporters so column
 *  order, translations and traceability fields can never drift apart. */
export function caseExportRows(cases: TestCase[], t: TFunction): Array<Array<string | number>> {
  const actions = stepsText(cases, "action");
  const expected = stepsText(cases, "expected");
  return cases.map((c, index) => [
    c.id ?? index + 1,
    c.title,
    c.module,
    c.test_category
      ? t(`testcase.category.${c.test_category}`, { defaultValue: c.test_category })
      : "",
    t(`testcase.type.${c.case_type}`, { defaultValue: c.case_type }),
    c.priority,
    t(`testcase.method.${c.design_method}`, { defaultValue: c.design_method }),
    c.preconditions,
    actions[index],
    expected[index],
    (Array.isArray(c.test_points) ? c.test_points : []).map((p) => p.title).join("\n"),
    (Array.isArray(c.requirement_refs) ? c.requirement_refs : [])
      .map((ref) => `「${ref.quote}」— ${ref.source_title ?? ""}`)
      .join("\n"),
    c.requirement_ref,
  ]);
}

/** Column headers — same order as caseExportRows. */
export function caseExportHeaders(t: TFunction): string[] {
  return [
    t("testcase.export.id", { defaultValue: "ID" }),
    t("testcase.export.title", { defaultValue: "Title" }),
    t("testcase.export.module", { defaultValue: "Module" }),
    t("testcase.export.category", { defaultValue: "Test Category" }),
    t("testcase.export.type", { defaultValue: "Type" }),
    t("testcase.export.priority", { defaultValue: "Priority" }),
    t("testcase.export.method", { defaultValue: "Design Method" }),
    t("testcase.export.preconditions", { defaultValue: "Preconditions" }),
    t("testcase.export.steps", { defaultValue: "Steps" }),
    t("testcase.export.expected", { defaultValue: "Expected Result" }),
    t("testcase.export.points", { defaultValue: "Test Points" }),
    t("testcase.export.quotes", { defaultValue: "Source Quotes" }),
    t("testcase.export.requirement", { defaultValue: "Linked Requirement" }),
  ];
}

/** Trigger a browser download for an in-memory blob. */
export function downloadBlob(filename: string, blob: Blob): void {
  const url = URL.createObjectURL(blob);
  const anchor = document.createElement("a");
  anchor.href = url;
  anchor.download = filename;
  anchor.click();
  URL.revokeObjectURL(url);
}

/** CSV export (UTF-8 BOM so Excel opens it with the right encoding). */
export function exportCasesToCsv(cases: TestCase[], t: TFunction): void {
  const escape = (value: string | number) => {
    const s = String(value);
    return /[",\n]/.test(s) ? `"${s.replace(/"/g, '""')}"` : s;
  };
  const lines = [caseExportHeaders(t), ...caseExportRows(cases, t)].map((row) => row.map(escape).join(","));
  downloadBlob(
    `test-cases-${new Date().toISOString().slice(0, 10)}.csv`,
    new Blob(["﻿" + lines.join("\n")], { type: "text/csv;charset=utf-8" }),
  );
}

/** JSON export — full traceability shape for downstream tooling. */
export function exportCasesToJson(cases: TestCase[]): void {
  const payload = cases.map((c) => ({
    id: c.id,
    title: c.title,
    module: c.module,
    test_category: c.test_category,
    case_type: c.case_type,
    priority: c.priority,
    design_method: c.design_method,
    preconditions: c.preconditions,
    steps: c.steps,
    requirement_ref: c.requirement_ref,
    requirement_refs: c.requirement_refs ?? [],
    test_points: (c.test_points ?? []).map((p) => ({ id: p.id, title: p.title })),
    status: c.status,
    batch_id: c.batch_id,
  }));
  downloadBlob(
    `test-cases-${new Date().toISOString().slice(0, 10)}.json`,
    new Blob([JSON.stringify(payload, null, 2)], { type: "application/json" }),
  );
}
