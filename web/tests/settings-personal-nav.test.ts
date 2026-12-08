import test from "node:test";
import assert from "node:assert/strict";
import { settingsAccessFromAuthStatus } from "../features/settings/navigation/settings-access";
import { visibleSettingsPages } from "../features/settings/navigation/settings-pages";
import { SETTINGS_PAGE_GROUPS } from "../features/settings/navigation/settings-pages";

const base = {
  resolved: true,
  hideAdminOnly: true,
  showLearnerOnly: false,
  showGuardianOnly: false,
};

test("personal settings page is offered to ordinary users only, first in its group", () => {
  const keys = visibleSettingsPages({
    ...base,
    showPersonalSettings: true,
  }).map((page) => page.key);
  assert.ok(keys.includes("personal"));

  const modelGroup = SETTINGS_PAGE_GROUPS.find(
    (group) => group.label.en === "Models & services",
  );
  assert.equal(modelGroup?.keys[0], "personal");
});

test("personal settings page is hidden from admins and unauthenticated scopes", () => {
  for (const access of [
    { ...base, hideAdminOnly: false, showPersonalSettings: false },
    { ...base, showPersonalSettings: false },
  ]) {
    assert.ok(
      !visibleSettingsPages(access).some((page) => page.key === "personal"),
    );
  }
});

test("auth status maps to personal-settings visibility exactly for ordinary users", () => {
  const ordinary = settingsAccessFromAuthStatus({
    enabled: true,
    authenticated: true,
    is_admin: false,
  } as never);
  assert.equal(ordinary.showPersonalSettings, true);

  const admin = settingsAccessFromAuthStatus({
    enabled: true,
    authenticated: true,
    is_admin: true,
  } as never);
  assert.equal(admin.showPersonalSettings, false);

  const authDisabled = settingsAccessFromAuthStatus({
    enabled: false,
    authenticated: true,
    is_admin: false,
  } as never);
  assert.equal(authDisabled.showPersonalSettings, false);

  const anonymous = settingsAccessFromAuthStatus({
    enabled: true,
    authenticated: false,
    is_admin: false,
  } as never);
  assert.equal(anonymous.showPersonalSettings, false);
});
