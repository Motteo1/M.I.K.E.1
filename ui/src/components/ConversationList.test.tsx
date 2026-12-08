import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { ConversationList } from "./ConversationList";
import type { ConversationSummary } from "../types";

const conversations: ConversationSummary[] = [
  { id: "c2", title: "Release plan", message_count: 4, last_message_at: "2026-12-08T10:00:00Z" },
  { id: "c1", title: null, message_count: 1, last_message_at: "2026-12-07T10:00:00Z" },
];

describe("ConversationList", () => {
  it("lists conversations and marks the active one", () => {
    render(
      <ConversationList
        conversations={conversations}
        activeId="c2"
        onSelect={() => {}}
        onNew={() => {}}
        onRefresh={() => {}}
      />,
    );
    expect(screen.getByText("Release plan")).toBeInTheDocument();
    expect(screen.getByText("Untitled conversation")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: /release plan/i })).toHaveAttribute(
      "aria-current",
      "true",
    );
  });

  it("selects a conversation and starts a new one", async () => {
    const onSelect = vi.fn();
    const onNew = vi.fn();
    render(
      <ConversationList
        conversations={conversations}
        activeId={null}
        onSelect={onSelect}
        onNew={onNew}
        onRefresh={() => {}}
      />,
    );
    await userEvent.click(screen.getByRole("button", { name: /release plan/i }));
    expect(onSelect).toHaveBeenCalledWith("c2");
    await userEvent.click(screen.getByRole("button", { name: /new conversation/i }));
    expect(onNew).toHaveBeenCalled();
  });

  it("shows an empty state", () => {
    render(
      <ConversationList
        conversations={[]}
        activeId={null}
        onSelect={() => {}}
        onNew={() => {}}
        onRefresh={() => {}}
      />,
    );
    expect(screen.getByRole("status")).toHaveTextContent(/no conversations/i);
  });
});
