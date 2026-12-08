import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { App } from "./App";

const { apiFetchMock } = vi.hoisted(() => ({ apiFetchMock: vi.fn() }));

vi.mock("./api", () => ({
  UNAUTHORIZED_EVENT: "mike:unauthorized",
  isAuthenticated: () => true,
  logout: vi.fn(),
  apiFetch: apiFetchMock,
}));

function defaultResponse(path: string): unknown {
  if (path === "/v1/tasks") {
    return {
      items: [
        { id: "t1", title: "Ship the UI", status: "open", priority: 1, due_date: null },
      ],
    };
  }
  if (path.startsWith("/v1/approvals")) return { items: [] };
  if (path === "/v1/conversations") return [];
  if (path === "/v1/diagnostic/runs") return [];
  if (path.startsWith("/v1/conversations/")) {
    return {
      id: "c1",
      title: "Release plan",
      message_count: 0,
      messages: [],
    };
  }
  return { items: [] };
}

beforeEach(() => {
  localStorage.clear();
  apiFetchMock.mockReset();
  apiFetchMock.mockImplementation(async (path: string) => defaultResponse(path));
});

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

  it("creates a task through the gateway", async () => {
    render(<App />);
    const user = userEvent.setup();
    await user.click(screen.getByRole("tab", { name: /Tasks/ }));
    await user.type(screen.getByLabelText(/task title/i), "Plan the sprint");
    await user.selectOptions(screen.getByLabelText(/priority/i), "high");
    await user.click(screen.getByRole("button", { name: /add task/i }));

    await waitFor(() =>
      expect(apiFetchMock).toHaveBeenCalledWith(
        "/v1/tasks",
        expect.objectContaining({
          method: "POST",
          body: expect.stringContaining('"title":"Plan the sprint"'),
        }),
      ),
    );
  });

  it("opens the factor dialog for a Tier 2 approval and submits it", async () => {
    apiFetchMock.mockImplementation(async (path: string) => {
      if (path.startsWith("/v1/approvals")) {
        return {
          items: [
            {
              id: "a1",
              action_type: "send_email",
              tier: 2,
              status: "pending",
              summary: "Send the draft to Ana",
              batch_id: null,
              risk_score: 0.5,
              urgency_score: 0.4,
              scope_score: 0.3,
              created_at: "2026-12-08T00:00:00Z",
            },
          ],
        };
      }
      return defaultResponse(path);
    });

    render(<App />);
    const user = userEvent.setup();
    await user.click(screen.getByRole("tab", { name: /Approvals/ }));
    expect(await screen.findByText("Send the draft to Ana")).toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "Approve" }));

    expect(screen.getByRole("dialog")).toBeInTheDocument();
    await user.type(screen.getByLabelText(/account password/i), "secret");
    await user.click(screen.getByRole("button", { name: /approve request/i }));

    await waitFor(() =>
      expect(apiFetchMock).toHaveBeenCalledWith(
        "/v1/approvals/a1/approve",
        expect.objectContaining({
          method: "POST",
          body: JSON.stringify({ password: "secret" }),
        }),
      ),
    );
  });

  it("approves every request in a batch through the batch endpoint", async () => {
    apiFetchMock.mockImplementation(async (path: string) => {
      if (path.startsWith("/v1/approvals")) {
        const item = {
          action_type: "send_email",
          tier: 2,
          status: "pending",
          summary: "Send the draft",
          risk_score: 0.5,
          urgency_score: 0.4,
          scope_score: 0.3,
          created_at: "2026-12-08T00:00:00Z",
        };
        return {
          items: [
            { ...item, id: "b1", batch_id: "batch-7" },
            { ...item, id: "b2", batch_id: "batch-7", summary: "Send the follow-up" },
          ],
        };
      }
      return defaultResponse(path);
    });

    render(<App />);
    const user = userEvent.setup();
    await user.click(screen.getByRole("tab", { name: /Approvals/ }));
    await user.click(await screen.findByRole("button", { name: /approve all/i }));
    await user.type(screen.getByLabelText(/account password/i), "secret");
    await user.click(screen.getByRole("button", { name: /approve request/i }));

    await waitFor(() =>
      expect(apiFetchMock).toHaveBeenCalledWith(
        "/v1/batches/batch-7/approve-all",
        expect.objectContaining({
          method: "POST",
          body: JSON.stringify({ password: "secret" }),
        }),
      ),
    );
  });

  it("starts a manual diagnostic run", async () => {
    render(<App />);
    const user = userEvent.setup();
    await user.click(screen.getByRole("tab", { name: "Diagnostics" }));
    await user.click(await screen.findByRole("button", { name: /run diagnostic/i }));

    await waitFor(() =>
      expect(apiFetchMock).toHaveBeenCalledWith(
        "/v1/diagnostic/run",
        expect.objectContaining({
          method: "POST",
          body: JSON.stringify({ trigger: "manual" }),
        }),
      ),
    );
  });

  it("loads a conversation and continues it", async () => {
    apiFetchMock.mockImplementation(async (path: string) => {
      if (path === "/v1/conversations") {
        return [
          {
            id: "c1",
            title: "Release plan",
            message_count: 2,
            last_message_at: "2026-12-08T10:00:00Z",
          },
        ];
      }
      if (path === "/v1/conversations/c1") {
        return {
          id: "c1",
          title: "Release plan",
          message_count: 2,
          messages: [
            { id: "m1", role: "user", content: "Hello", created_at: "2026-12-08T09:00:00Z" },
            {
              id: "m2",
              role: "assistant",
              content: "How can I help?",
              created_at: "2026-12-08T09:01:00Z",
            },
          ],
        };
      }
      if (path === "/v1/chat") {
        return { reply: "On it.", conversation_id: "c1", message_id: "m3" };
      }
      return defaultResponse(path);
    });

    render(<App />);
    const user = userEvent.setup();
    await user.click(screen.getByRole("tab", { name: "Chat" }));
    await user.click(await screen.findByRole("button", { name: /release plan/i }));
    expect(await screen.findByText("How can I help?")).toBeInTheDocument();

    await user.type(screen.getByLabelText("Message"), "Continue");
    await user.click(screen.getByRole("button", { name: /send/i }));

    await waitFor(() =>
      expect(apiFetchMock).toHaveBeenCalledWith(
        "/v1/chat",
        expect.objectContaining({
          method: "POST",
          body: JSON.stringify({ message: "Continue", conversation_id: "c1" }),
        }),
      ),
    );
  });
});
