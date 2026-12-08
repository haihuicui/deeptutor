import test from "node:test";
import assert from "node:assert/strict";

import ExcelJS from "exceljs";

import {
  ImportParseError,
  parseUserImportFile,
} from "../lib/user-import";

/** Wrap text/bytes in the File shape the parser consumes. */
function fileOf(name: string, content: BlobPart): File {
  return new File([content], name);
}

test("parses a plain two-column CSV", async () => {
  const rows = await parseUserImportFile(
    fileOf("roster.csv", "zhangsan,password-1\nlisi,password-2\n"),
  );
  assert.deepEqual(rows, [
    { username: "zhangsan", password: "password-1" },
    { username: "lisi", password: "password-2" },
  ]);
});

test("skips a Chinese header row and the UTF-8 BOM", async () => {
  const rows = await parseUserImportFile(
    fileOf("roster.csv", "﻿用户名,密码\n张三,password-1\n"),
  );
  assert.deepEqual(rows, [{ username: "张三", password: "password-1" }]);
});

test("auto-detects tab-delimited files", async () => {
  const rows = await parseUserImportFile(
    fileOf("roster.tsv", "用户名\t密码\n王五\tpassword-3\n"),
  );
  assert.deepEqual(rows, [{ username: "王五", password: "password-3" }]);
});

test("ignores extra columns so wider rosters stay compatible", async () => {
  const rows = await parseUserImportFile(
    fileOf("roster.csv", "username,password,role,note\n张三,password-1,admin,试用\n"),
  );
  assert.deepEqual(rows, [{ username: "张三", password: "password-1" }]);
});

test("quoted cells protect embedded delimiters", async () => {
  const rows = await parseUserImportFile(
    fileOf("roster.csv", '"zhang,san","p@ss,word"\n'),
  );
  assert.deepEqual(rows, [{ username: "zhang,san", password: "p@ss,word" }]);
});

test("empty lines are skipped but a missing password stays visible as a row", async () => {
  const rows = await parseUserImportFile(
    fileOf("roster.csv", "zhangsan,password-1\n\n\nno-password-only,\n"),
  );
  assert.deepEqual(rows, [
    { username: "zhangsan", password: "password-1" },
    { username: "no-password-only", password: "" },
  ]);
});

test("parses the first worksheet of an xlsx file", async () => {
  const workbook = new ExcelJS.Workbook();
  const sheet = workbook.addWorksheet("users");
  sheet.addRow(["用户名", "密码"]);
  sheet.addRow(["张三", "password-1"]);
  sheet.addRow(["lisi@example.com", "password-2"]);
  const buffer = await workbook.xlsx.writeBuffer();

  const rows = await parseUserImportFile(
    fileOf("roster.xlsx", new Uint8Array(buffer as ArrayBuffer)),
  );
  assert.deepEqual(rows, [
    { username: "张三", password: "password-1" },
    { username: "lisi@example.com", password: "password-2" },
  ]);
});

test("rejects unsupported file types with a typed error", async () => {
  await assert.rejects(
    () => parseUserImportFile(fileOf("roster.json", "[]")),
    (error: unknown) => error instanceof ImportParseError,
  );
});
