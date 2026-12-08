"use client";

import type { TFunction } from "i18next";
import type { TestCase } from "@/lib/testcase-types";
import { caseExportHeaders, caseExportRows, downloadBlob } from "@/components/testcase/export-formats";

/**
 * Export test cases to an .xlsx workbook (exceljs is already a dependency).
 * Columns come from the shared export table in export-formats.ts, so Excel,
 * CSV and JSON can never drift apart.
 */
export async function exportCasesToExcel(
  cases: TestCase[],
  t: TFunction,
): Promise<void> {
  const ExcelJS = await import("exceljs");
  const workbook = new ExcelJS.Workbook();
  const sheet = workbook.addWorksheet("Test Cases");

  sheet.addRow(caseExportHeaders(t));
  sheet.getRow(1).font = { bold: true };

  for (const row of caseExportRows(cases, t)) {
    sheet.addRow(row);
  }

  for (const column of [2, 8, 9, 10, 11, 12]) {
    sheet.getColumn(column).alignment = { wrapText: true, vertical: "top" };
  }
  sheet.getColumn(2).width = 40;
  sheet.getColumn(8).width = 24;
  sheet.getColumn(9).width = 48;
  sheet.getColumn(10).width = 48;
  sheet.getColumn(11).width = 32;
  sheet.getColumn(12).width = 48;

  const buffer = await workbook.xlsx.writeBuffer();
  const blob = new Blob([buffer], {
    type: "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
  });
  downloadBlob(`test-cases-${new Date().toISOString().slice(0, 10)}.xlsx`, blob);
}
