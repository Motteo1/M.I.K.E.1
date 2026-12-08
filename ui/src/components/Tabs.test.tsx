import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { Tabs } from "./Tabs";

const tabs = [
  { id: "today", label: "Today" },
  { id: "approvals", label: "Approvals", badge: 3 },
  { id: "tasks", label: "Tasks" },
];

describe("Tabs", () => {
  it("marks the active tab and exposes counts", () => {
    render(<Tabs tabs={tabs} active="today" onChange={() => {}} />);
    expect(screen.getByRole("tab", { name: "Today" })).toHaveAttribute("aria-selected", "true");
    expect(screen.getByRole("tab", { name: /Approvals/ })).toHaveTextContent("3");
  });

  it("selects a tab on click", async () => {
    const onChange = vi.fn();
    render(<Tabs tabs={tabs} active="today" onChange={onChange} />);
    await userEvent.click(screen.getByRole("tab", { name: "Tasks" }));
    expect(onChange).toHaveBeenCalledWith("tasks");
  });

  it("moves selection with arrow keys", async () => {
    const onChange = vi.fn();
    render(<Tabs tabs={tabs} active="today" onChange={onChange} />);
    screen.getByRole("tab", { name: "Today" }).focus();
    await userEvent.keyboard("{ArrowRight}");
    expect(onChange).toHaveBeenCalledWith("approvals");
    await userEvent.keyboard("{End}");
    expect(onChange).toHaveBeenCalledWith("tasks");
  });
});
