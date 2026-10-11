import { useCallback, useEffect, useState } from "react";
import { apiFetch } from "../api";

export type ScheduleKind = "event" | "activity" | "task";

export interface ScheduleItem {
  kind: ScheduleKind;
  id: string;
  title: string;
  start: string;
  end?: string;
  /** Present for facebook… present only for "activity" items. */
  flexibility?: "fixed" | "flexible";
  resolution_status?: string;
  priority?: number;
}

export interface ScheduleConflict {
  id: string;
  title: string;
  desired_start: string;
  desired_end: string;
  busy_start: string;
  busy_end: string;
  severity: "hard" | "soft";
  tier_required: number;
}

interface Props {
  /** Override the poll interval (ms); 0 disables polling (test option). */
  pollMs?: number;
  /** Fetch overrides for tests/offline injection. */
  fetchTimeline?: () => Promise<{ items: ScheduleItem[] }>;
  fetchConflicts?: () => Promise<{ items: ScheduleConflict[] }>;
}

const KIND_LABEL: Record<ScheduleKind, string> = {
  event: "Event",
  activity: "Activity",
  task: "Task",
};

function timeLabel(iso: string): string {
  return new Date(iso).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" });
}

function conflictWindow(c: ScheduleConflict): string {
  return `${timeLabel(c.desired_start)}–${timeLabel(c.desired_end)} overlaps ${timeLabel(c.busy_start)}–${timeLabel(c.busy_end)}`;
}

export function SchedulePanel({ pollMs = 30_000, fetchTimeline, fetchConflicts }: Props) {
  const [items, setItems] = useState<ScheduleItem[]>([]);
  const [conflicts, setConflicts] = useState<ScheduleConflict[]>([]);

  const getTimeline = fetchTimeline ?? (async () =>
    (await apiFetch<{ items: ScheduleItem[] }>("/api/v1/schedule/timeline")).items);
  const getConflicts = fetchConflicts ?? (async () =>
    (await apiFetch<{ items: ScheduleConflict[] }>("/api/v1/schedule/conflicts")).items);

  const refresh = useCallback(async () => {
    try {
      const timeline = await getTimeline();
      setItems(Array.isArray(timeline) ? timeline : timeline.items);
    } catch {
      // Offline or auth-expired: keep the last known timeline (P5-T02 semantics).
    }
    try {
      const report = await getConflicts();
      setConflicts(Array.isArray(report) ? report : report.items);
    } catch {
      // Same offline tolerance for the conflict report.
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [fetchTimeline, fetchConflicts]);

  useEffect(() => {
    void refresh();
    if (pollMs <= 0) return;
    const t = setInterval(() => void refresh(), pollMs);
    return () => clearInterval(t);
  }, [refresh, pollMs]);

  return (
    <section className="schedule-panel" aria-label="Schedule">
      {conflicts.length > 0 && (
        <ul className="schedule-conflicts" role="list" aria-label="Schedule conflicts">
          {conflicts.map((c) => (
            <li
              key={c.id}
              data-testid={`conflict-${c.id}`}
              className={`schedule-conflict severity-${c.severity}`}
            >
              <strong>{c.title}</strong>
              <span className="conflict-detail">{conflictWindow(c)}</span>
              {c.tier_required > 1 && (
                <span className="tier-badge tier-badge-2" data-testid={`conflict-tier-${c.id}`}>
                  Tier {c.tier_required} approval needed
                </span>
              )}
            </li>
          ))}
        </ul>
      )}
      <ul role="list" aria-label="Upcoming schedule">
        {items.length === 0 && <li data-testid="schedule-empty">Nothing scheduled.</li>}
        {items.map((i) => (
          <li key={i.id} data-testid={`schedule-${i.kind}-${i.id}`}>
            <span className={`kind-badge kind-${i.kind}`}>{KIND_LABEL[i.kind]}</span>
            <span className="event-time">{timeLabel(i.start)}</span>
            <span className="event-title">{i.title}</span>
            {i.kind === "activity" && i.flexibility === "fixed" && (
              <span className="fixed-mark" aria-label="fixed activity">🔒</span>
            )}
          </li>
        ))}
      </ul>
    </section>
  );
}
