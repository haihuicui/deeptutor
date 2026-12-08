/**
 * Client-side parser for the admin batch user import.
 *
 * The roster is two columns today — username, password — but every reader
 * below takes the first two cells and ignores the rest, so extra columns
 * added later (role hints, display names) never break older files. The first
 * row is treated as a header when its cells look like labels rather than
 * credentials.
 */

export interface ParsedImportRow {
  username: string;
  password: string;
}

export class ImportParseError extends Error {}

const HEADER_HINTS = /^(username|password|user|account|email|name|用户名|账号|账户|密码|口令|姓名|邮箱)$/i;

/** Strip the UTF-8 BOM Excel likes to prepend when exporting CSV. */
function stripBom(text: string): string {
  return text.replace(/^﻿/, "");
}

/**
 * Minimal RFC4180-ish CSV line splitter: quotes protect delimiters and are
 * doubled to escape. Good enough for Excel exports; multi-line quoted cells
 * are not expected in a credentials roster.
 */
function splitCsvLine(line: string, delimiter: string): string[] {
  const cells: string[] = [];
  let current = "";
  let inQuotes = false;
  for (let i = 0; i < line.length; i += 1) {
    const ch = line[i];
    if (inQuotes) {
      if (ch === '"') {
        if (line[i + 1] === '"') {
          current += '"';
          i += 1;
        } else {
          inQuotes = false;
        }
      } else {
        current += ch;
      }
    } else if (ch === '"') {
      inQuotes = true;
    } else if (ch === delimiter) {
      cells.push(current);
      current = "";
    } else {
      current += ch;
    }
  }
  cells.push(current);
  return cells.map((cell) => cell.trim());
}

function detectDelimiter(line: string): string {
  const candidates = ["\t", ",", ";"];
  let best = ",";
  let bestCount = 0;
  for (const candidate of candidates) {
    const count = splitCsvLine(line, candidate).length - 1;
    if (count > bestCount) {
      best = candidate;
      bestCount = count;
    }
  }
  return best;
}

function looksLikeHeader(cells: string[]): boolean {
  return cells.slice(0, 2).some((cell) => HEADER_HINTS.test(cell));
}

function toRows(records: string[][]): ParsedImportRow[] {
  const rows: ParsedImportRow[] = [];
  for (const record of records) {
    const username = (record[0] ?? "").trim();
    const password = (record[1] ?? "").trim();
    // Skip fully empty lines; a missing second column still surfaces as a
    // row so the import result can flag it rather than silently dropping it.
    if (!username && !password) continue;
    rows.push({ username, password });
  }
  return rows;
}

function parseCsv(text: string): ParsedImportRow[] {
  const lines = stripBom(text)
    .split(/\r\n|\r|\n/)
    .filter((line) => line.trim().length > 0);
  if (lines.length === 0) return [];
  const delimiter = detectDelimiter(lines[0]);
  let records = lines.map((line) => splitCsvLine(line, delimiter));
  if (records.length > 0 && looksLikeHeader(records[0])) {
    records = records.slice(1);
  }
  return toRows(records);
}

async function parseExcel(file: File): Promise<ParsedImportRow[]> {
  // exceljs is heavy — load it only when an actual spreadsheet lands.
  const ExcelJS = await import("exceljs");
  const workbook = new ExcelJS.Workbook();
  await workbook.xlsx.load(await file.arrayBuffer());
  const sheet = workbook.worksheets[0];
  if (!sheet) return [];
  const records: string[][] = [];
  sheet.eachRow((row) => {
    const cells: string[] = [];
    // exceljs row.values is 1-indexed; pull the first two cells explicitly.
    for (let col = 1; col <= 2; col += 1) {
      const value = row.getCell(col).value;
      cells.push(
        value === null || value === undefined
          ? ""
          : typeof value === "object"
            ? // Rich text / formula results expose a readable form differently;
              // fall back to the cell's rendered text.
              String(row.getCell(col).text ?? "")
            : String(value),
      );
    }
    records.push(cells);
  });
  const nonEmpty = records.filter((record) => record.some((cell) => cell.trim().length > 0));
  const body =
    nonEmpty.length > 0 && looksLikeHeader(nonEmpty[0]) ? nonEmpty.slice(1) : nonEmpty;
  return toRows(body);
}

/** Parse a .csv/.tsv/.txt or .xlsx/.xls roster into username/password rows. */
export async function parseUserImportFile(file: File): Promise<ParsedImportRow[]> {
  const name = file.name.toLowerCase();
  if (name.endsWith(".xlsx") || name.endsWith(".xls")) {
    return parseExcel(file);
  }
  if (name.endsWith(".csv") || name.endsWith(".tsv") || name.endsWith(".txt")) {
    return parseCsv(await file.text());
  }
  throw new ImportParseError("unsupported-file-type");
}
