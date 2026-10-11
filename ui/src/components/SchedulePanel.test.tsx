import { render, screen, waitFor } from "@testing-library/react";
import { SchedulePanel } from "./SchedulePanel";
import type { ScheduleConflict, ScheduleItem } from "./SchedulePanel";

const EVENTS: ScheduleItem[] = [
  { kind: "event", id: "a1", title: "Standup", start: "2026-10-12T09:00:00Z", end: "2026-10-12T09:15:00Z" },
  { kind: "activity", id: "a2", title: "Deep work", start: "2026-10-12T10:00:00Z", flexibility: "flexible", resolution_status: "scheduled" },
  { kind: "task", id: "a3", title: "File taxes", start: "2026-10-12T17:00:00Z", priority: 1 },
];

const CONFLICT: ScheduleConflict = {
  id: "c1",
  title: "Fixed call",
  desired_start: "2026-10-12T12:00:00Z",
  desired_end: "2026-10-12T12:45:00Z",
  busy_start: "2026-10-12T12:00:00Z",
  busy_end: "2026-10-12T13:00:00Z",
  severity: "hard",
  tier_required: 1,
};

describe("SchedulePanel", () => {
  it("renders the unified timeline (events, activities, tasks) merged", async () => {
    render(
      <SchedulePanel
        pollMs={0}
        fetchTimeline={async () => ({ items: EVENTS })}
        fetchConflicts={async () => ({ items: [] })}
      />,
    );
    await waitFor(() => expect(screen.getByText("Standup")).toBeInTheDocument());
    expect(screen.getByText("Deep work")).toBeInTheDocument();
    expect(screen.getByText("File taxes")).toBeInTheDocument();
  });

  it("marks fixed activities and shows tier requiring conflicts", async () => {
    const googleConflict: ScheduleConflict = { ...CONFLICT, tier_required: 2 };
    render(
      <SchedulePanel
        pollMs={0}
        fetchTimeline={async () => ({ items: EVENTS })}
        fetchConflicts={async () => ({ items: [googleConflict] })}
      />,
    );
    await waitFor(() => expect(screen.getByText("Fixed call")).toBeInTheDocument());
    expect(screen.getByText(/Tier 2 approval needed/i)).toBeInTheDocument();
  });

  it("keeps the last known data when the API goes offline", async () => {
    const failing = async () => {
      throw new Error("network down");
    };
    render(
      <SchedulePanel
        pollMs={0}
        fetchTimeline={async () => ({ items: EVENTS })}
        fetchConflicts={failing}
      />,
    );
    await waitFor(() => expect(screen.getByText("Standup")).toBeInTheDocument());
    // The failing conflict fetch must not clear the earlier timeline.
    expect(screen.getByText("Deep work")).toBeInTheDocument();
  });
});
