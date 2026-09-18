import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { Chat } from "./Chat";
import type { ChatMessage } from "../types";

describe("Chat", () => {
  it("renders message history with role distinction", () => {
    const messages: ChatMessage[] = [
      { id: "m1", role: "user", content: "Hello Mike", created_at: "2026-09-18T00:00:00Z" },
      { id: "m2", role: "assistant", content: "Hi! How can I help?", created_at: "2026-09-18T00:00:01Z" },
    ];
    render(<Chat messages={messages} onSend={() => {}} />);
    const userMsg = screen.getByTestId("msg-m1");
    expect(userMsg.className).toMatch(/user/);
    const botMsg = screen.getByTestId("msg-m2");
    expect(botMsg.className).toMatch(/assistant/);
  });

  it("clears the input and calls onSend on submit", async () => {
    const onSend = vi.fn();
    render(<Chat messages={[]} onSend={onSend} />);
    const input = screen.getByRole("textbox");
    await userEvent.type(input, "Draft an email to Ana");
    await userEvent.click(screen.getByRole("button", { name: /send/i }));
    expect(onSend).toHaveBeenCalledWith("Draft an email to Ana");
    expect(input).toHaveValue("");
  });

  it("does not call onSend for empty input", async () => {
    const onSend = vi.fn();
    render(<Chat messages={[]} onSend={onSend} />);
    await userEvent.click(screen.getByRole("button", { name: /send/i }));
    expect(onSend).not.toHaveBeenCalled();
  });
});
