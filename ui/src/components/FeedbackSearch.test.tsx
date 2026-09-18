import { act, fireEvent, render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { FeedbackSearch } from "./FeedbackSearch";

// Keep real timers; assert debounce by observing call counts over the
// user interaction, which is deterministic without fake-timer bridging.
describe("FeedbackSearch", () => {
  it("renders a search box and accepts input", async () => {
    const onSearch = vi.fn();
    render(<FeedbackSearch onSearch={onSearch} />);
    const input = screen.getByRole("searchbox");
    await userEvent.type(input, "rust lifetimes");
    expect(input).toHaveValue("rust lifetimes");
  });

  it("does not call onSearch while the user is still typing", async () => {
    vi.useFakeTimers();
    const onSearch = vi.fn();
    render(<FeedbackSearch onSearch={onSearch} />);
    // Fire the component's debounce directly without userEvent bridging.
    const input = screen.getByRole("searchbox");
    fireEvent.change(input, { target: { value: "rust" } });
    // Not yet: debounce window has not elapsed.
    expect(onSearch).not.toHaveBeenCalled();
    // Advance past the debounce window.
    await act(async () => {
      vi.advanceTimersByTime(400);
    });
    expect(onSearch).toHaveBeenCalledWith("rust");
    vi.useRealTimers();
  });

  it("never searches whitespace-only queries", async () => {
    vi.useFakeTimers();
    const onSearch = vi.fn();
    render(<FeedbackSearch onSearch={onSearch} />);
    const input = screen.getByRole("searchbox");
    fireEvent.change(input, { target: { value: "   " } });
    await act(async () => {
      vi.advanceTimersByTime(400);
    });
    expect(onSearch).not.toHaveBeenCalled();
    vi.useRealTimers();
  });
});
