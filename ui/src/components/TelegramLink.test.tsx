import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { TelegramLink } from "./TelegramLink";

const rootFetch = vi.fn();

vi.mock("../api", () => ({
  rootFetch: (path: string, init?: RequestInit) => rootFetch(path, init),
}));

describe("TelegramLink", () => {
  beforeEach(() => {
    rootFetch.mockReset();
    rootFetch.mockImplementation(async (path: string) => {
      if (path === "/auth/telegram/link-code") {
        return { code: "ABCD2345", expires_at: new Date().toISOString() };
      }
      return { linked: false, chat_id: null, pin_set: false };
    });
  });

  it("shows the not-linked state", async () => {
    render(<TelegramLink />);
    expect(await screen.findByText("Not linked")).toBeInTheDocument();
  });

  it("creates and shows a one-time code", async () => {
    render(<TelegramLink />);
    await userEvent.click(screen.getByRole("button", { name: /create link code/i }));
    expect(await screen.findByTestId("link-code")).toHaveTextContent("ABCD2345");
    expect(rootFetch).toHaveBeenCalledWith("/auth/telegram/link-code", { method: "POST" });
  });
});
