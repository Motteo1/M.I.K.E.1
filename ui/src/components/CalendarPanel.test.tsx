import { render, screen } from "@testing-library/react";
import { CalendarPanel } from "./CalendarPanel";
import type { CalendarEvent } from "../types";

describe("CalendarPanel", () => {
  it("renders events ordered by start time", () => {
    const events: CalendarEvent[] = [
      { id: "e2", title: "Later meeting", start: "2026-09-18T15:00:00Z", end: "2026-09-18T16:00:00Z" },
      { id: "e1", title: "Standup", start: "2026-09-18T09:00:00Z", end: "2026-09-18T09:15:00Z" },
    ];
    render(<CalendarPanel events={events} />);
    const list = screen.getByRole("list");
    const items = Array.from(list.querySelectorAll("[data-testid^='event-']"));
    expect(items[0].textContent).toContain("Standup");
    expect(items[1].textContent).toContain("Later meeting");
  });
});
