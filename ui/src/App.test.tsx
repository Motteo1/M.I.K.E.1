import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { App } from "./App";

vi.mock("./api", () => ({
  UNAUTHORIZED_EVENT: "mike:unauthorized",
  isAuthenticated: () => true,
  logout: vi.fn(),
  apiFetch: vi.fn(async (path: string) => {
    if (path.startsWith("/v1/tasks")) {
      return { items: [{ id: "t1", title: "Ship the UI", status: "open", priority: 1, due_date: null }] };
    }
    if (path.startsWith("/v1/approvals")) return { items: [] };
    if (path.startsWith("/v1/interests")) return { items: [] };
    return { items: [] };
  }),
}));

describe("App shell", () => {
  it("renders the tab navigation and reaches every panel", async () => {
    render(<App />);

    expect(await screen.findByRole("heading", { level: 2, name: "Today" })).toBeInTheDocument();
    expect(screen.getByRole("tab", { name: /Tasks/ })).toHaveTextContent("1");

    const user = userEvent.setup();
    await user.click(screen.getByRole("tab", { name: "Chat" }));
    expect(screen.getByRole("heading", { level: 2, name: "Chat with Mike" })).toBeInTheDocument();

    await user.click(screen.getByRole("tab", { name: /Approvals/ }));
    expect(screen.getByRole("heading", { level: 2, name: "Approvals" })).toBeInTheDocument();

    await user.click(screen.getByRole("tab", { name: /Tasks/ }));
    expect(screen.getByRole("heading", { level: 2, name: "Tasks" })).toBeInTheDocument();
    expect(await screen.findByTestId("task-t1")).toBeInTheDocument();

    await user.click(screen.getByRole("tab", { name: "Calendar" }));
    expect(screen.getByRole("heading", { level: 2, name: "Calendar" })).toBeInTheDocument();

    await user.click(screen.getByRole("tab", { name: "Knowledge" }));
    expect(screen.getByRole("heading", { level: 2, name: "Knowledge" })).toBeInTheDocument();

    await user.click(screen.getByRole("tab", { name: "Insights" }));
    expect(screen.getByRole("heading", { level: 2, name: "Insights" })).toBeInTheDocument();

    await user.click(screen.getByRole("tab", { name: "Tools" }));
    expect(screen.getByRole("heading", { level: 2, name: "Tools" })).toBeInTheDocument();

    await user.click(screen.getByRole("tab", { name: "Settings" }));
    expect(screen.getByRole("heading", { level: 2, name: "Settings" })).toBeInTheDocument();

    await user.click(screen.getByRole("tab", { name: "Diagnostics" }));
    expect(screen.getByRole("heading", { level: 2, name: "Diagnostics" })).toBeInTheDocument();
  });

  it("switches themes from the header", async () => {
    render(<App />);
    const user = userEvent.setup();
    await user.click(screen.getByRole("button", { name: "Dark" }));
    expect(document.documentElement.dataset.theme).toBe("dark");
    await user.click(screen.getByRole("button", { name: "Light" }));
    expect(document.documentElement.dataset.theme).toBe("light");
  });
});
