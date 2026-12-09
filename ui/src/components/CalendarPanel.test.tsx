import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { CalendarPanel } from "./CalendarPanel";
import type { CalendarEvent } from "../types";

/** An ISO time on the current day, so the default week view contains it. */
function todayAt(hour: number, minute = 0): string {
  const date = new Date();
  date.setHours(hour, minute, 0, 0);
  return date.toISOString();
}

describe("CalendarPanel", () => {
  it("renders events ordered by start time", () => {
    const events: CalendarEvent[] = [
      { id: "e2", title: "Later meeting", start: todayAt(15), end: todayAt(16) },
      { id: "e1", title: "Standup", start: todayAt(9), end: todayAt(9, 15) },
    ];
    render(<CalendarPanel events={events} />);
    const list = screen.getByRole("list");
    const items = Array.from(list.querySelectorAll("[data-testid^='event-']"));
    expect(items[0].textContent).toContain("Standup");
    expect(items[1].textContent).toContain("Later meeting");
  });

  it("shows event details when an event is clicked", async () => {
    const events: CalendarEvent[] = [
      { id: "e1", title: "Standup", start: todayAt(9), end: todayAt(9, 15) },
    ];
    render(<CalendarPanel events={events} />);
    await userEvent.click(screen.getByTestId("event-e1"));
    expect(await screen.findByTestId("event-detail")).toHaveTextContent("Standup");
  });
});
