import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { TaskList } from "./TaskList";
import type { Task } from "../types";

describe("TaskList", () => {
  it("renders tasks with priority classes", () => {
    const tasks: Task[] = [
      { id: "t1", title: "Ship release", priority: "high", done: false },
      { id: "t2", title: "Read paper", priority: "low", done: false },
    ];
    render(<TaskList tasks={tasks} onToggle={() => {}} />);
    expect(screen.getByTestId("task-t1").className).toMatch(/high/);
    expect(screen.getByTestId("task-t2").className).toMatch(/low/);
  });

  it("emits toggle with task id", async () => {
    const onToggle = vi.fn();
    const tasks: Task[] = [{ id: "t1", title: "Ship release", priority: "high", done: false }];
    render(<TaskList tasks={tasks} onToggle={onToggle} />);
    await userEvent.click(screen.getByRole("checkbox"));
    expect(onToggle).toHaveBeenCalledWith("t1");
  });
});
