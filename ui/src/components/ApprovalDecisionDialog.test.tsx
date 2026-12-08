import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { ApprovalDecisionDialog } from "./ApprovalDecisionDialog";
import type { ApprovalRequest } from "../types";

const request = (over: Partial<ApprovalRequest> = {}): ApprovalRequest => ({
  id: "a1",
  action_type: "send_email",
  tier: 2,
  status: "pending",
  summary: "Send the draft to Ana",
  dimensions: { risk: 0.5, urgency: 0.5, scope: 0.3 },
  created_at: "2026-12-08T00:00:00Z",
  ...over,
});

describe("ApprovalDecisionDialog", () => {
  it("requires a password or PIN for a Tier 2 approval", async () => {
    const onConfirm = vi.fn();
    render(
      <ApprovalDecisionDialog
        request={request({ tier: 2 })}
        action="approve"
        onCancel={() => {}}
        onConfirm={onConfirm}
      />,
    );

    await userEvent.click(screen.getByRole("button", { name: /approve request/i }));
    expect(onConfirm).not.toHaveBeenCalled();
    expect(screen.getByRole("alert")).toHaveTextContent(/password or ui pin/i);

    await userEvent.type(screen.getByLabelText(/account password/i), "correct horse");
    await userEvent.click(screen.getByRole("button", { name: /approve request/i }));
    expect(onConfirm).toHaveBeenCalledWith({ password: "correct horse" });
  });

  it("requires password and authenticator code for Tier 3", async () => {
    const onConfirm = vi.fn();
    render(
      <ApprovalDecisionDialog
        request={request({ tier: 3 })}
        action="approve"
        onCancel={() => {}}
        onConfirm={onConfirm}
      />,
    );

    await userEvent.type(screen.getByLabelText(/account password/i), "correct horse");
    await userEvent.click(screen.getByRole("button", { name: /approve request/i }));
    expect(onConfirm).not.toHaveBeenCalled();
    expect(screen.getByRole("alert")).toHaveTextContent(/authenticator code/i);

    await userEvent.type(screen.getByLabelText(/authenticator code/i), "123456");
    await userEvent.click(screen.getByRole("button", { name: /approve request/i }));
    expect(onConfirm).toHaveBeenCalledWith({
      password: "correct horse",
      totp_code: "123456",
    });
  });

  it("approves a Tier 1 request without extra factors", async () => {
    const onConfirm = vi.fn();
    render(
      <ApprovalDecisionDialog
        request={request({ tier: 1 })}
        action="approve"
        onCancel={() => {}}
        onConfirm={onConfirm}
      />,
    );

    expect(screen.queryByLabelText(/account password/i)).not.toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: /approve request/i }));
    expect(onConfirm).toHaveBeenCalledWith({});
  });

  it("keeps keyboard focus inside the modal", async () => {
    render(
      <ApprovalDecisionDialog
        request={request({ tier: 2 })}
        action="approve"
        onCancel={() => {}}
        onConfirm={() => {}}
      />,
    );
    const dialog = screen.getByRole("dialog");
    const user = userEvent.setup();

    expect(dialog.contains(document.activeElement)).toBe(true);
    for (let i = 0; i < 8; i += 1) await user.tab();
    expect(dialog.contains(document.activeElement)).toBe(true);
  });

  it("rejects without factors after confirmation", async () => {
    const onConfirm = vi.fn();
    render(
      <ApprovalDecisionDialog
        request={request({ tier: 3 })}
        action="reject"
        onCancel={() => {}}
        onConfirm={onConfirm}
      />,
    );

    expect(screen.queryByLabelText(/authenticator code/i)).not.toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: /reject request/i }));
    expect(onConfirm).toHaveBeenCalledWith({});
  });
});
