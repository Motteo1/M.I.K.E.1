import { useCallback, useEffect, useRef, useState } from "react";
import { apiFetch } from "../api";

export interface ReminderItem {
  kind: "calendar" | "task";
  id: string;
  title: string;
  minutes_before?: number;
  fire_at?: string;
  due_date?: string | null;
}

interface Props {
  /** Override the poll interval (ms); 0 disables polling (tests). */
  pollMs?: number;
  fetchDue?: () => Promise<ReminderItem[]>;
}

/** Ask once for Web Notification permission (pop-up reminders). */
export async function ensureNotificationPermission(): Promise<boolean> {
  if (typeof Notification === "undefined") return false;
  if (Notification.permission === "granted") return true;
  if (Notification.permission === "denied") return false;
  try {
    return (await Notification.requestPermission()) === "granted";
  } catch {
    return false;
  }
}

/** Fire a browser notification for reminders not seen before. */
export function notifyNew(
  items: ReminderItem[],
  seen: Set<string>,
): Set<string> {
  const next = new Set(seen);
  if (typeof Notification === "undefined" || Notification.permission !== "granted") {
    for (const item of items) next.add(item.id);
    return next;
  }
  for (const item of items) {
    if (seen.has(item.id)) continue;
    try {
      const body =
        item.kind === "calendar" && item.minutes_before !== undefined
          ? `Starts in ${item.minutes_before} minute(s).`
          : "Due today.";
      new Notification(`M.I.K.E. reminder: ${item.title}`, { body });
    } catch {
      // Notification constructor can throw in some contexts; the in-app
      // list is the fallback surface.
    }
    next.add(item.id);
  }
  return next;
}

export function ReminderBell({ pollMs = 60_000, fetchDue }: Props) {
  const [items, setItems] = useState<ReminderItem[]>([]);
  const [open, setOpen] = useState(false);
  const seenRef = useRef<Set<string>>(new Set());
  const doFetch = fetchDue ?? (async () =>
    (
      await apiFetch<{ items: ReminderItem[] }>("/api/v1/reminders/due")
    ).items);

  const refresh = useCallback(async () => {
    try {
      const due = await doFetch();
      setItems(due);
      seenRef.current = notifyNew(due, seenRef.current);
    } catch {
      // Offline or auth-expired: keep the last known list, retry next poll.
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [fetchDue]);

  useEffect(() => {
    void refresh();
    if (pollMs <= 0) return;
    const t = setInterval(() => void refresh(), pollMs);
    return () => clearInterval(t);
  }, [refresh, pollMs]);

  return (
    <div className="reminder-bell" data-testid="reminder-bell">
      <button
        type="button"
        aria-label={`Reminders: ${items.length} due`}
        onClick={() => {
          setOpen((o) => !o);
          void ensureNotificationPermission();
        }}
      >
        🔔
        {items.length > 0 && (
          <span className="reminder-badge" data-testid="reminder-count">
            {items.length}
          </span>
        )}
      </button>
      {open && (
        <ul role="list" aria-label="Due reminders">
          {items.length === 0 && <li>Nothing due right now.</li>}
          {items.map((item) => (
            <li key={item.id} data-testid={`reminder-${item.id}`}>
              <strong>{item.title}</strong>{" "}
              <small>
                {item.kind === "calendar"
                  ? `starts in ${item.minutes_before} min`
                  : "due today"}
              </small>
            </li>
          ))}
        </ul>
      )}
    </div>
  );
}
