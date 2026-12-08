import assert from "node:assert/strict";
import test from "node:test";

import { newUuid } from "../lib/uuid";

const UUID_V4 =
  /^[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$/;

test("newUuid returns a v4 UUID when crypto.randomUUID is available", () => {
  assert.match(newUuid(), UUID_V4);
});

test("newUuid falls back to getRandomValues when randomUUID is unavailable (plain-HTTP deployments)", () => {
  const original = globalThis.crypto?.randomUUID;
  const cryptoObject = globalThis.crypto as {
    randomUUID?: typeof globalThis.crypto.randomUUID;
  };
  if (cryptoObject) cryptoObject.randomUUID = undefined;
  try {
    assert.match(newUuid(), UUID_V4);
  } finally {
    if (cryptoObject) cryptoObject.randomUUID = original;
  }
});
