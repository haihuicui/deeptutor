import { fireEvent, render, screen } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";
import { PointCard } from "@/components/testcase/test-points/PointCard";
import type { TestPoint } from "@/lib/testcase-types";

vi.mock("react-i18next", () => ({
  useTranslation: () => ({
    t: (key: string, options?: { defaultValue?: string }) =>
      options?.defaultValue ?? key,
    i18n: { language: "en" },
  }),
}));

function point(overrides: Partial<TestPoint> = {}): TestPoint {
  return {
    id: 7,
    batch_id: "ab1",
    scenario_id: null,
    point_key: "tp_1",
    title: "Login locks after 5 failures",
    intent: "verify the lockout rule",
    module: "auth",
    test_category: "functional",
    design_methods: ["boundary_value"],
    priority_suggested: "P0",
    type_payload: {},
    source_quotes: [],
    quote_status: "verified",
    confidence: 0.9,
    needs_attention: false,
    review_status: "pending",
    updated_at: 1000,
    ...overrides,
  };
}

function renderCard(tp: TestPoint) {
  const handlers = {
    onToggleSelect: vi.fn(),
    onApprove: vi.fn(),
    onReject: vi.fn(),
    onEdit: vi.fn(),
    onDelete: vi.fn(),
  };
  render(<PointCard point={tp} selected={false} {...handlers} />);
  return handlers;
}

describe("PointCard expert review", () => {
  it("shows no expert chip without an opinion", () => {
    renderCard(point());
    expect(screen.queryByText(/expert:/)).toBeNull();
  });

  it("renders the advisory chip when an expert verdict exists", () => {
    renderCard(
      point({
        ai_review: {
          verdict: "approve",
          comment: "faithful to the quotes",
          reviewer_kind: "partner",
          reviewer_id: "p1",
          reviewer_name: "Reviewer",
          reviewed_at: 900,
          run_id: "r1",
        },
      }),
    );
    expect(screen.getAllByText("expert: approve").length).toBeGreaterThan(0);
  });

  it("expanded card shows the comment and Accept fires the verdict action", () => {
    const handlers = renderCard(
      point({
        ai_review: {
          verdict: "reject",
          comment: "contradicts the source",
          reviewer_kind: "partner",
          reviewer_id: "p1",
          reviewer_name: "Reviewer",
          reviewed_at: 900,
          run_id: "r1",
        },
      }),
    );
    // Expand the card.
    fireEvent.click(screen.getByRole("button", { name: /Login locks/ }));
    expect(screen.getByText("contradicts the source")).toBeInTheDocument();
    expect(screen.getByText("Reviewer")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: /Accept suggestion/ }));
    expect(handlers.onReject).toHaveBeenCalledWith(7);
    expect(handlers.onApprove).not.toHaveBeenCalled();
  });

  it("flags a suggestion that predates the latest edit", () => {
    renderCard(
      point({
        updated_at: 2000,
        ai_review: {
          verdict: "approve",
          comment: "ok",
          reviewer_kind: "group",
          reviewer_id: "g1",
          reviewer_name: "Panel",
          reviewed_at: 900,
          run_id: "r1",
          members: [
            { partner_id: "p1", name: "A", verdict: "approve" },
            { partner_id: "p2", name: "B", verdict: "uncertain" },
          ],
        },
      }),
    );
    fireEvent.click(screen.getByRole("button", { name: /Login locks/ }));
    expect(
      screen.getByText("suggestion predates the latest edit"),
    ).toBeInTheDocument();
    expect(screen.getByText(/A: approve · B: uncertain/)).toBeInTheDocument();
  });
});
