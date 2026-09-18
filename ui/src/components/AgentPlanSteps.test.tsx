import { render, screen } from "@testing-library/react";
import { AgentPlanSteps } from "./AgentPlanSteps";
import type { AgentPlanStep } from "../types";

const steps: AgentPlanStep[] = [
  { index: 0, title: "Gather materials", status: "completed", min_tier: 0 },
  { index: 1, title: "Book flight", status: "awaiting_approval", min_tier: 2 },
  { index: 2, title: "Pack bags", status: "pending", min_tier: 0 },
];

describe("AgentPlanSteps", () => {
  it("renders steps in plan order", () => {
    render(<AgentPlanSteps steps={steps} />);
    const items = screen.getAllByTestId(/^plan-step-/);
    expect(items).toHaveLength(3);
    expect(items[0].textContent).toContain("Gather materials");
    expect(items[1].textContent).toContain("Book flight");
  });

  it("flags checkpoint steps that require elevated tiers", () => {
    render(<AgentPlanSteps steps={steps} />);
    const checkpoint = screen.getByTestId("plan-step-1");
    expect(checkpoint.textContent).toMatch(/tier\s*2/i);
  });

  it("marks awaiting-approval steps distinctly", () => {
    render(<AgentPlanSteps steps={steps} />);
    expect(screen.getByTestId("plan-step-1").className).toMatch(/awaiting_approval/);
  });
});
