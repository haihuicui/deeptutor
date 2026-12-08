import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { beforeEach, expect, it, vi } from "vitest";
import PersonalSettingsSection from "@/features/settings/sections/PersonalSettingsSection";
import {
  fetchPersonalCatalog,
  reseedPersonalCatalog,
} from "@/lib/personal-settings-api";

const reloadSettings = vi.fn(() => Promise.resolve());
const setToast = vi.fn();

vi.mock("react-i18next", () => ({
  useTranslation: () => ({
    t: (key: string, vars?: Record<string, unknown>) =>
      vars ? `${key} ${JSON.stringify(vars)}` : key,
    i18n: { language: "en" },
  }),
}));
vi.mock("@/features/settings/store/SettingsStore", () => ({
  useSettings: () => ({ reloadSettings, setToast }),
}));
vi.mock("@/lib/llm-options", () => ({
  invalidateLLMOptionsCache: vi.fn(),
}));
vi.mock("@/lib/personal-settings-api", () => ({
  fetchPersonalCatalog: vi.fn(),
  reseedPersonalCatalog: vi.fn(() => Promise.resolve({ version: 1 })),
}));

const emptyCatalog = { services: {} };
const configuredCatalog = {
  services: {
    llm: {
      profiles: [{ id: "p1", models: [{ id: "m1", model: "gpt-4o-mini" }] }],
      active_profile_id: "p1",
    },
  },
};

beforeEach(() => {
  vi.clearAllMocks();
});

it("states the standing rule and links every model page", async () => {
  vi.mocked(fetchPersonalCatalog).mockResolvedValue({
    catalog: emptyCatalog,
    enabled: true,
  });
  render(<PersonalSettingsSection />);

  expect(
    await screen.findByText(
      "Your account runs on your own model configuration and API keys.",
    ),
  ).toBeInTheDocument();
  // Ordinary accounts always use their own catalog — there is no opt-out switch.
  expect(screen.queryByRole("switch")).not.toBeInTheDocument();
  expect(
    screen.getByRole("link", { name: /Language models/ }),
  ).toHaveAttribute("href", "/settings/llm");
  expect(
    screen.getByRole("link", { name: /Embedding models/ }),
  ).toHaveAttribute("href", "/settings/embedding");
});

it("shows configured status per service from the personal catalog", async () => {
  vi.mocked(fetchPersonalCatalog).mockResolvedValue({
    catalog: configuredCatalog,
    enabled: true,
  });
  render(<PersonalSettingsSection />);

  // One service (llm) holds a real model, the rest are unconfigured.
  expect(await screen.findByText("Configured")).toBeInTheDocument();
  expect(screen.getAllByText("Not configured").length).toBeGreaterThan(0);
});

it("re-importing asks for confirmation and reseeds from the platform", async () => {
  vi.mocked(fetchPersonalCatalog).mockResolvedValue({
    catalog: configuredCatalog,
    enabled: true,
  });
  render(<PersonalSettingsSection />);

  fireEvent.click(
    await screen.findByRole("button", {
      name: "Re-import platform configuration",
    }),
  );
  fireEvent.click(await screen.findByRole("button", { name: "Re-import" }));
  await waitFor(() => expect(reseedPersonalCatalog).toHaveBeenCalled());
  await waitFor(() => expect(reloadSettings).toHaveBeenCalled());
});
