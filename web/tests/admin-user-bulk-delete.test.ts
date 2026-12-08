import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import path from "node:path";
import test from "node:test";

const adminApi = readFileSync(
  path.resolve(process.cwd(), "lib/admin-api.ts"),
  "utf8",
);
const usersPage = readFileSync(
  path.resolve(process.cwd(), "app/(admin)/admin/users/page.tsx"),
  "utf8",
);
const en = JSON.parse(
  readFileSync(path.resolve(process.cwd(), "locales/en/app.json"), "utf8"),
) as Record<string, string>;
const zh = JSON.parse(
  readFileSync(path.resolve(process.cwd(), "locales/zh/app.json"), "utf8"),
) as Record<string, string>;

test("admin api exposes a bulk-delete client for the roster endpoint", () => {
  assert.match(adminApi, /export async function deleteUsers\(/);
  assert.match(adminApi, /\/api\/auth\/users\/bulk-delete/);
  assert.match(adminApi, /deleted: number;/);
  assert.match(adminApi, /failed: number;/);
});

test("users page wires selection, the bulk bar, and the confirm dialog", () => {
  assert.match(usersPage, /selectedUsernames/);
  assert.match(usersPage, /kind: "bulk-delete"/);
  assert.match(usersPage, /toggleSelectAll/);
  assert.match(usersPage, /deleteUsers\(confirmTarget\.usernames\)/);
  // Your own account must stay unselectable — the backend rejects self-deletion.
  assert.match(usersPage, /u\.username !== currentUser/);
});

test("bulk-delete copy exists in both locales", () => {
  const keys = [
    "{{count}} selected",
    "Clear selection",
    "Delete selected ({{count}})",
    "Delete users",
    "{{count}} users selected",
    "This permanently removes the selected accounts and their assignments. This cannot be undone.",
    "Failed to delete {{count}} users ({{failures}})",
    "Select all users",
    "Select {{username}}",
  ];
  for (const key of keys) {
    assert.ok(en[key], `en missing: ${key}`);
    assert.ok(zh[key], `zh missing: ${key}`);
  }
});

test("password floor is 4 characters in the create dialog and locales", () => {
  assert.match(usersPage, /createPassword\.length < 4/);
  assert.ok(en["Password must be at least 4 characters."]);
  assert.ok(zh["Password must be at least 4 characters."]);
  assert.ok(en["Password (≥ 4 chars)"]);
  assert.ok(zh["Password (≥ 4 chars)"]);
  assert.ok(en["At least 4 characters"]);
  assert.ok(zh["At least 4 characters"]);
  assert.equal(en["Password must be at least 8 characters."], undefined);
  assert.equal(zh["Password must be at least 8 characters."], undefined);
});

test("users page paginates the roster with 10/100/200 page sizes", () => {
  assert.match(usersPage, /setPageSize/);
  assert.match(usersPage, /\[10, 100, 200\]/);
  assert.match(usersPage, /filteredUsers\.slice\(/);
  assert.match(usersPage, /pagedUsers\.map/);
  for (const key of [
    "Rows per page",
    "Page {{page}} of {{pages}}",
    "Previous page",
    "Next page",
  ]) {
    assert.ok(en[key], `en missing: ${key}`);
    assert.ok(zh[key], `zh missing: ${key}`);
  }
});
