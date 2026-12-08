import { beforeEach, expect, it } from "vitest";
import {
  readNavLayout,
  writeNavLayout,
  resolveNavLayout,
} from "@/lib/sidebar-layout";
import {
  PRIMARY_NAV_HREFS,
  DEFAULT_COLLAPSED_NAV,
  SECONDARY_NAV,
  isNavActive,
} from "@/components/sidebar/nav-entries";

beforeEach(() => localStorage.clear());

it("new profiles see the testing platform first and learning folded away", () => {
  expect(readNavLayout()).toBeNull();
  const resolved = resolveNavLayout(
    PRIMARY_NAV_HREFS,
    readNavLayout(),
    DEFAULT_COLLAPSED_NAV
  );
  expect(resolved.visible).toEqual([
    "/dashboard",
    "/test-design",
    "/test-points",
    "/cases",
    "/co-writer",
    "/learning/reading",
    "/wiki",
    "/space",
    "/agents",
    "/partners",
  ]);
  expect(resolved.collapsed).toEqual(["/learning"]);
  expect(resolved.customized).toBe(false);
  expect(SECONDARY_NAV.map(item => item.href)).toEqual([
    "/help",
    "/showcase",
    "/settings",
  ]);
});

it("the exact hub entry never highlights alongside its promoted child", () => {
  // Document Study lives under the Study Center's route prefix; without the
  // exact flag both rows would light up on every reading page.
  expect(isNavActive("/learning/reading", "/learning/reading")).toBe(true);
  expect(isNavActive("/learning/reading", "/learning")).toBe(false);
  expect(isNavActive("/learning", "/learning")).toBe(true);
});

it("storage round trips an intentionally expanded layout without reapplying defaults", () => {
  writeNavLayout({ order: PRIMARY_NAV_HREFS, collapsed: [] });
  expect(readNavLayout()).toEqual({ order: PRIMARY_NAV_HREFS, collapsed: [] });
  expect(
    resolveNavLayout(PRIMARY_NAV_HREFS, readNavLayout(), DEFAULT_COLLAPSED_NAV)
      .collapsed
  ).toEqual([]);
});
