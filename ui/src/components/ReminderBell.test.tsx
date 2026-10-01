import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { ReminderBell } from "./ReminderBell";
import type { ReminderItem } from "./ReminderBell";

const item = (over: Partial<ReminderItem> = {}): ReminderItem => ({
  kind: "calendar",
  id: "evt-1:60",
  title: "Dentist",
  minutes_before: 60,
  ...over,
});

describe("ReminderBell", () => {
  it("shows the due count badge and lists reminders", async () => {
    render(
      <ReminderBell pollMs={0} fetchDue={async () => [item(), item({ id: "task-9", kind: "task", title: "File taxes" })]} />,
    );
    await waitFor(() => expect(screen.getByTestId("reminder-count")).toHaveTextContent("2"));
    await userEvent.click(screen.getByRole("button"));
    const list = screen.getByRole("list", { name: /due reminders/i });
    expect(within(list).getByText("Dentist")).toBeInTheDocument();
    expect(within(list).getByText("File taxes")).toBeInTheDocument();
    expect(within(list).getByText(/starts in 60 min/)).toBeInTheDocument();
    expect(within(list).getByText(/due today/)).toBeInTheDocument();
  });

  it("shows the empty state when nothing is due", async () => {
    render(<ReminderBell pollMs={0} fetchDue={async () => []} />);
    await userEvent.click(screen.getByRole("button"));
    const list = screen.getByRole("list", { name: /due reminders/i });
    expect(within(list).getByText(/nothing due/i)).toBeInTheDocument();
    expect(screen.queryByTestId("reminder-count")).not.toBeInTheDocument();
  });

  it("keeps the last list when the API errors (offline tolerance)", async () => {
    let fail = false;
    const fetchDue = async (): Promise<ReminderItem[]> => {
      if (fail) throw new Error("offline");
      return [item()];
    };
    render(<ReminderBell pollMs={0} fetchDue={fetchDue} />);
    await waitFor(() => expect(screen.getByTestId("reminder-count")).toHaveTextContent("1"));
    fail = true;
    await userEvent.click(screen.getByRole("button"));
    expect(within(screen.getByRole("list")).getByText("Dentist")).toBeInTheDocument();
  });
});
