import type { CalendarEvent } from "../types";

interface Props {
  events: CalendarEvent[];
}

export function CalendarPanel({ events }: Props) {
  const sorted = [...events].sort(
    (a, b) => new Date(a.start).getTime() - new Date(b.start).getTime(),
  );
  return (
    <section className="calendar-panel" aria-label="Calendar">
      <ul role="list">
        {sorted.map((e) => (
          <li key={e.id} data-testid={`event-${e.id}`}>
            <span className="event-time">
              {new Date(e.start).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" })}
            </span>
            <span className="event-title">{e.title}</span>
          </li>
        ))}
      </ul>
    </section>
  );
}
