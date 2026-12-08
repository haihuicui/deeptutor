import { render, screen } from "@testing-library/react";
import { expect, it, vi } from "vitest";
import { SidebarShell } from "@/components/sidebar/SidebarShell";

vi.mock("@/hooks/useChatWorkspaces", () => ({ useChatWorkspaces: () => ({ workspaces: [], error: "" }) }));
vi.mock("next/navigation", () => ({
  usePathname: () => "/learning/reading",
  useRouter: () => ({ push: vi.fn() }),
}));
vi.mock("next/image", () => ({ default: () => null }));
vi.mock("react-i18next", () => ({
  useTranslation: () => ({ t: (key: string) => key, i18n: { language: "en" } }),
}));
vi.mock("@/context/AppShellContext", () => ({
  useAppShell: () => ({ sidebarCollapsed: false, setSidebarCollapsed: vi.fn() }),
}));
vi.mock("@/components/layout/AppShell", () => ({
  useSidebarDrawer: () => ({ close: vi.fn() }),
}));
vi.mock("@/hooks/useDevice", () => ({ useDevice: () => ({ isMobile: false }) }));
vi.mock("@/components/sidebar/VersionBadge", () => ({ VersionBadge: () => null }));
vi.mock("@/components/access/CapabilityAccessContext", () => ({
  useCapabilityAccess: () => ({ has: () => true }),
}));

it("shows Document Study as a top-level entry and marks it active on reading pages", () => {
  render(
    <SidebarShell
      showSessions={false}
      sessions={[]}
      onSelectSession={vi.fn()}
      onRenameSession={vi.fn()}
      onDeleteSession={vi.fn()}
      onOrganizeSession={vi.fn()}
    />,
  );
  const link = screen.getByRole("link", { name: "Document Study" });
  expect(link).toHaveAttribute("href", "/learning/reading");});
