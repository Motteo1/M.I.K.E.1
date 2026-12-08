import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { PlannerPanel } from "./PlannerPanel";
import type { AgentPlanResult } from "../types";

const plan: AgentPlanResult = {
  plan_id: "p1",
  title: "Kyoto trip",
  status: "ready",
  overall_progress: 0,
  created_at: "2026-09-18T00:00:00Z",
  steps: [
    { index: 0, title: "Research neighborhoods", status: "pending", min_approval_tier: 0 },
    { index: 1, title: "Book the hotel", status: "pending", min_approval_tier: 2 },
  ],
};

describe("PlannerPanel", () => {
  it("requires a goal", async () => {
    const onCreate = vi.fn();
    render(<PlannerPanel plan={null} onCreate={onCreate} />);

    await userEvent.click(screen.getByRole("button", { name: /create plan/i }));

    expect(onCreate).not.toHaveBeenCalled();
    expect(screen.getByRole("alert")).toHaveTextContent(/describe the goal/i);
  });

  it("submits the trimmed goal", async () => {
    const onCreate = vi.fn();
    render(<PlannerPanel plan={null} onCreate={onCreate} />);

    await userEvent.type(screen.getByLabelText(/goal/i), "  Plan Kyoto  ");
    await userEvent.click(screen.getByRole("button", { name: /create plan/i }));

    expect(onCreate).toHaveBeenCalledWith("Plan Kyoto");
  });

  it("renders the plan and its checkpointed steps", () => {
    render(<PlannerPanel plan={plan} onCreate={() => {}} />);

    expect(screen.getByText("Kyoto trip")).toBeInTheDocument();
    expect(screen.getByText("Research neighborhoods")).toBeInTheDocument();
    expect(screen.getByText("Book the hotel")).toBeInTheDocument();
    expect(screen.getByText(/2 steps/)).toBeInTheDocument();
  });
});
