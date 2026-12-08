import { fireEvent, render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { TaskComposer } from "./TaskComposer";

describe("TaskComposer", () => {
  it("creates a task with title, priority and due date", async () => {
    const onCreate = vi.fn();
    render(<TaskComposer onCreate={onCreate} />);

    await userEvent.type(screen.getByLabelText(/task title/i), "Plan the sprint");
    await userEvent.selectOptions(screen.getByLabelText(/priority/i), "high");
    fireEvent.change(screen.getByLabelText(/due date/i), { target: { value: "2026-12-10" } });
    await userEvent.click(screen.getByRole("button", { name: /add task/i }));

    expect(onCreate).toHaveBeenCalledWith({
      title: "Plan the sprint",
      priority: "high",
      due: "2026-12-10",
    });
    expect(screen.getByLabelText(/task title/i)).toHaveValue("");
  });

  it("does not create empty tasks", async () => {
    const onCreate = vi.fn();
    render(<TaskComposer onCreate={onCreate} />);
    await userEvent.click(screen.getByRole("button", { name: /add task/i }));
    expect(onCreate).not.toHaveBeenCalled();
  });

  it("shows API errors passed by the parent", () => {
    render(<TaskComposer onCreate={() => {}} error="Task service unavailable" />);
    expect(screen.getByRole("alert")).toHaveTextContent("Task service unavailable");
  });
});
