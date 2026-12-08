import { render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { ApprovalDashboard } from "./ApprovalDashboard";
import type { ApprovalRequest } from "../types";

const req = (over: Partial<ApprovalRequest> = {}): ApprovalRequest => ({
  id: "a1",
  action_type: "deploy_tool",
  tier: 2,
  status: "pending",
  summary: "Deploy blog tool",
  dimensions: { risk: 0.8, urgency: 0.4, scope: 0.6 },
  created_at: "2026-09-18T00:00:00Z",
  ...over,
});

describe("ApprovalDashboard", () => {
  it("renders a card per pending request", () => {
    render(
      <ApprovalDashboard
        requests={[req({ id: "a1" }), req({ id: "a2", summary: "Second" })]}
        onApprove={() => {}}
        onReject={() => {}}
      />,
    );
    expect(screen.getByText("Deploy blog tool")).toBeInTheDocument();
    expect(screen.getByText("Second")).toBeInTheDocument();
  });

  it("applies a tier-specific class to each card", () => {
    render(
      <ApprovalDashboard
        requests={[req({ tier: 3 })]}
        onApprove={() => {}}
        onReject={() => {}}
      />,
    );
    const card = screen.getByTestId("approval-card-a1");
    expect(card.className).toMatch(/tier-3/);
  });

  it("renders dimension bars with value-proportional widths", () => {
    render(
      <ApprovalDashboard
        requests={[req({ dimensions: { risk: 0.8, urgency: 0.4, scope: 0.6 } })]}
        onApprove={() => {}}
        onReject={() => {}}
      />,
    );
    const card = screen.getByTestId("approval-card-a1");
    const riskBar = within(card).getByTestId("dim-bar-risk");
    expect(riskBar.getAttribute("data-width")).toBe("80");
    const urgencyBar = within(card).getByTestId("dim-bar-urgency");
    expect(urgencyBar.getAttribute("data-width")).toBe("40");
  });

  it("collapses requests sharing a batch_id under a batch header", () => {
    const batched = [
      req({ id: "b1", batch_id: "batch-7", summary: "Item one" }),
      req({ id: "b2", batch_id: "batch-7", summary: "Item two" }),
      req({ id: "solo" }),
    ];
    render(
      <ApprovalDashboard
        requests={batched}
        onApprove={() => {}}
        onReject={() => {}}
      />,
    );
    const batch = screen.getByTestId("batch-batch-7");
    expect(within(batch).getByText("Item one")).toBeInTheDocument();
    expect(within(batch).getByText("Item two")).toBeInTheDocument();
    expect(screen.getByTestId("approval-card-solo")).toBeInTheDocument();
  });

  it("emits batch decisions with the batch id and its requests", async () => {
    const onApproveBatch = vi.fn();
    const onRejectBatch = vi.fn();
    const batched = [
      req({ id: "b1", batch_id: "batch-7" }),
      req({ id: "b2", batch_id: "batch-7" }),
    ];
    render(
      <ApprovalDashboard
        requests={batched}
        onApprove={() => {}}
        onReject={() => {}}
        onApproveBatch={onApproveBatch}
        onRejectBatch={onRejectBatch}
      />,
    );
    const batch = screen.getByTestId("batch-batch-7");

    await userEvent.click(within(batch).getByRole("button", { name: /approve all/i }));
    await userEvent.click(within(batch).getByRole("button", { name: /reject all/i }));

    expect(onApproveBatch).toHaveBeenCalledWith("batch-7", batched);
    expect(onRejectBatch).toHaveBeenCalledWith("batch-7", batched);
  });

  it("emits onApprove with the request id when approve is clicked", async () => {
    const onApprove = vi.fn();
    render(
      <ApprovalDashboard
        requests={[req()]}
        onApprove={onApprove}
        onReject={() => {}}
      />,
    );
    await userEvent.click(screen.getByRole("button", { name: /approve/i }));
    expect(onApprove).toHaveBeenCalledWith("a1");
  });

  it("emits onReject with the request id when reject is clicked", async () => {
    const onReject = vi.fn();
    render(
      <ApprovalDashboard
        requests={[req()]}
        onApprove={() => {}}
        onReject={onReject}
      />,
    );
    await userEvent.click(screen.getByRole("button", { name: /reject/i }));
    expect(onReject).toHaveBeenCalledWith("a1");
  });
});
