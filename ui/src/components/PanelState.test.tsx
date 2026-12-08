import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { PanelState } from "./PanelState";

describe("PanelState", () => {
  it("announces loading", () => {
    render(<PanelState status="loading" title="Loading tasks…" />);
    expect(screen.getByRole("status")).toHaveTextContent("Loading tasks…");
  });

  it("shows empty guidance", () => {
    render(<PanelState status="empty" title="No tasks yet" message="Create one in chat." />);
    expect(screen.getByRole("status")).toHaveTextContent("No tasks yet");
    expect(screen.getByText("Create one in chat.")).toBeInTheDocument();
  });

  it("announces errors and retries", async () => {
    const onRetry = vi.fn();
    render(<PanelState status="error" message="offline" onRetry={onRetry} />);
    expect(screen.getByRole("alert")).toHaveTextContent("offline");
    await userEvent.click(screen.getByRole("button", { name: /retry/i }));
    expect(onRetry).toHaveBeenCalled();
  });
});
