import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { ErrorBoundary } from "./ErrorBoundary";

function Bomb(): never {
  throw new Error("render exploded");
}

describe("ErrorBoundary", () => {
  it("shows a recovery surface and reloads on request", async () => {
    const reload = vi.fn();
    const original = window.location.reload;
    Object.defineProperty(window, "location", {
      configurable: true,
      value: { ...window.location, reload },
    });
    const consoleError = vi.spyOn(console, "error").mockImplementation(() => {});

    render(
      <ErrorBoundary>
        <Bomb />
      </ErrorBoundary>,
    );

    expect(screen.getByRole("alert")).toHaveTextContent(/something went wrong/i);
    expect(screen.getByText("render exploded")).toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: /reload mike/i }));
    expect(reload).toHaveBeenCalledTimes(1);

    consoleError.mockRestore();
    Object.defineProperty(window, "location", { configurable: true, value: original });
  });
});
