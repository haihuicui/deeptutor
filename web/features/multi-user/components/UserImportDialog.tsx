"use client";

import { useRef, useState } from "react";
import { useTranslation } from "react-i18next";
import {
  CheckCircle2,
  Download,
  FileSpreadsheet,
  Loader2,
  Upload,
  X,
  XCircle,
} from "lucide-react";

import {
  ImportParseError,
  parseUserImportFile,
  type ParsedImportRow,
} from "@/lib/user-import";
import { importUsers, type ImportUsersResult } from "@/lib/admin-api";

/**
 * Admin batch user import dialog. Flow: pick a .csv/.xlsx roster → preview the
 * parsed username/password rows → submit → per-row result summary. The parser
 * (lib/user-import.ts) reads the first two columns and ignores the rest, so
 * wider rosters stay compatible.
 */
export function UserImportDialog({
  open,
  onClose,
  onImported,
}: {
  open: boolean;
  onClose: () => void;
  onImported: () => void;
}) {
  const { t } = useTranslation();
  const fileInputRef = useRef<HTMLInputElement>(null);
  const [fileName, setFileName] = useState("");
  const [rows, setRows] = useState<ParsedImportRow[]>([]);
  const [parseError, setParseError] = useState("");
  const [importing, setImporting] = useState(false);
  const [result, setResult] = useState<ImportUsersResult | null>(null);

  if (!open) return null;

  function reset() {
    setFileName("");
    setRows([]);
    setParseError("");
    setImporting(false);
    setResult(null);
    if (fileInputRef.current) fileInputRef.current.value = "";
  }

  function handleClose() {
    if (importing) return;
    reset();
    onClose();
  }

  async function handleFile(file: File | undefined) {
    if (!file) return;
    setParseError("");
    setResult(null);
    setRows([]);
    setFileName(file.name);
    try {
      const parsed = await parseUserImportFile(file);
      if (parsed.length === 0) {
        setParseError(t("import.noRows", { defaultValue: "No valid rows found in the file." }));
      }
      setRows(parsed);
    } catch (error) {
      if (error instanceof ImportParseError) {
        setParseError(
          t("import.unsupportedType", {
            defaultValue: "Unsupported file type. Use .xlsx, .xls or .csv.",
          }),
        );
      } else {
        setParseError(
          t("import.parseFailed", {
            defaultValue: "Could not parse the file — check that column 1 is the username and column 2 the password.",
          }),
        );
      }
    }
  }

  function downloadTemplate() {
    const csv = "﻿用户名,密码\nzhangsan,Passw0rd!\n";
    const url = URL.createObjectURL(new Blob([csv], { type: "text/csv;charset=utf-8" }));
    const a = document.createElement("a");
    a.href = url;
    a.download = "user-import-template.csv";
    a.click();
    URL.revokeObjectURL(url);
  }

  async function handleImport() {
    if (importing || rows.length === 0) return;
    setImporting(true);
    setParseError("");
    try {
      const outcome = await importUsers(rows);
      setResult(outcome);
      if (outcome.created > 0) onImported();
    } catch (error) {
      setParseError(error instanceof Error ? error.message : t("Failed to import users"));
    } finally {
      setImporting(false);
    }
  }

  const failedResults = result?.results.filter((row) => !row.ok) ?? [];

  return (
    <div
      className="fixed inset-0 z-50 flex items-center justify-center bg-[var(--overlay)] px-4"
      role="dialog"
      aria-modal="true"
      onClick={handleClose}
    >
      <div
        onClick={(e) => e.stopPropagation()}
        className="flex w-full max-w-lg flex-col rounded-2xl border border-[var(--border)] bg-[var(--card)] p-5 shadow-xl"
      >
        <div className="mb-4 flex items-center justify-between">
          <h2 className="flex items-center gap-2 text-base font-semibold text-[var(--foreground)]">
            <FileSpreadsheet size={16} className="text-[var(--primary)]" />
            {t("import.title", { defaultValue: "Import users" })}
          </h2>
          <button
            type="button"
            onClick={handleClose}
            disabled={importing}
            className="rounded-md p-1 text-[var(--muted-foreground)] hover:bg-[var(--background)] hover:text-[var(--foreground)] disabled:opacity-40"
            aria-label={t("Close")}
          >
            <X size={16} />
          </button>
        </div>

        <p className="mb-3 text-xs leading-relaxed text-[var(--muted-foreground)]">
          {t("import.formatHint", {
            defaultValue:
              "Excel (.xlsx) or CSV, two columns: username, password. A header row is optional; extra columns are ignored.",
          })}
        </p>

        {/* File picker + template */}
        <div className="mb-4 flex items-center gap-2">
          <input
            ref={fileInputRef}
            type="file"
            accept=".csv,.tsv,.txt,.xlsx,.xls"
            className="hidden"
            onChange={(e) => void handleFile(e.target.files?.[0])}
          />
          <button
            type="button"
            onClick={() => fileInputRef.current?.click()}
            disabled={importing}
            className="flex items-center gap-1.5 rounded-lg border border-[var(--border)] px-3 py-1.5 text-sm text-[var(--foreground)] transition-colors hover:bg-[var(--background)] disabled:opacity-50"
          >
            <Upload size={14} />
            {fileName ||
              t("import.chooseFile", { defaultValue: "Choose file" })}
          </button>
          <button
            type="button"
            onClick={downloadTemplate}
            className="flex items-center gap-1.5 rounded-lg px-3 py-1.5 text-xs text-[var(--muted-foreground)] transition-colors hover:text-[var(--foreground)]"
          >
            <Download size={13} />
            {t("import.template", { defaultValue: "Download CSV template" })}
          </button>
        </div>

        {parseError && (
          <p className="mb-3 rounded-lg bg-red-500/10 px-3 py-2 text-sm text-red-500">
            {parseError}
          </p>
        )}

        {/* Preview */}
        {rows.length > 0 && !result && (
          <>
            <p className="mb-2 text-xs text-[var(--muted-foreground)]">
              {t("import.previewCount", {
                defaultValue: "{{count}} rows ready to import",
                count: rows.length,
              })}
            </p>
            <div className="mb-4 max-h-56 overflow-y-auto rounded-xl border border-[var(--border)]">
              <table className="w-full text-left text-xs">
                <thead className="sticky top-0 bg-[var(--background)]">
                  <tr className="text-[var(--muted-foreground)]">
                    <th className="px-3 py-2 font-medium">#</th>
                    <th className="px-3 py-2 font-medium">{t("Username")}</th>
                    <th className="px-3 py-2 font-medium">{t("Password")}</th>
                  </tr>
                </thead>
                <tbody>
                  {rows.map((row, index) => (
                    <tr
                      key={index}
                      className="border-t border-[var(--border)]/60 text-[var(--foreground)]"
                    >
                      <td className="px-3 py-1.5 text-[var(--muted-foreground)] tabular-nums">
                        {index + 1}
                      </td>
                      <td className="px-3 py-1.5">{row.username || "—"}</td>
                      <td className="px-3 py-1.5 text-[var(--muted-foreground)]">
                        {row.password ? "•".repeat(Math.min(row.password.length, 12)) : "—"}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </>
        )}

        {/* Result summary */}
        {result && (
          <div className="mb-4">
            <p
              className={`flex items-center gap-2 rounded-lg px-3 py-2 text-sm ${
                result.failed === 0
                  ? "bg-emerald-500/10 text-emerald-600 dark:text-emerald-400"
                  : "bg-amber-500/10 text-amber-700 dark:text-amber-300"
              }`}
            >
              {result.failed === 0 ? (
                <CheckCircle2 size={15} aria-hidden />
              ) : (
                <XCircle size={15} aria-hidden />
              )}
              {t("import.result", {
                defaultValue: "Import complete: {{created}} created, {{failed}} failed.",
                created: result.created,
                failed: result.failed,
              })}
            </p>
            {failedResults.length > 0 && (
              <div className="mt-2 max-h-40 overflow-y-auto rounded-xl border border-[var(--border)]">
                <ul className="divide-y divide-[var(--border)]/60 text-xs">
                  {failedResults.map((row) => (
                    <li key={row.index} className="flex items-center gap-2 px-3 py-1.5">
                      <span className="shrink-0 tabular-nums text-[var(--muted-foreground)]">
                        {t("import.rowNumber", { defaultValue: "Row {{index}}", index: row.index + 1 })}
                      </span>
                      <span className="min-w-0 flex-1 truncate text-[var(--foreground)]">
                        {row.username || "—"}
                      </span>
                      <span className="shrink-0 text-red-500">{row.error}</span>
                    </li>
                  ))}
                </ul>
              </div>
            )}
          </div>
        )}

        {/* Actions */}
        <div className="flex items-center justify-end gap-2">
          <button
            type="button"
            onClick={handleClose}
            disabled={importing}
            className="rounded-lg px-3 py-1.5 text-sm text-[var(--muted-foreground)] transition-colors hover:text-[var(--foreground)] disabled:opacity-40"
          >
            {result ? t("Close") : t("Cancel")}
          </button>
          {!result && (
            <button
              type="button"
              onClick={() => void handleImport()}
              disabled={importing || rows.length === 0}
              className="flex items-center gap-1.5 rounded-lg bg-[var(--primary)] px-3 py-1.5 text-sm font-medium text-[var(--primary-foreground)] transition-opacity hover:opacity-90 disabled:cursor-not-allowed disabled:opacity-50"
            >
              {importing && <Loader2 size={14} className="animate-spin" aria-hidden />}
              {importing
                ? t("import.importing", { defaultValue: "Importing…" })
                : t("import.submit", {
                    defaultValue: "Import {{count}} users",
                    count: rows.length,
                  })}
            </button>
          )}
        </div>
      </div>
    </div>
  );
}
