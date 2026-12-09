import { useMemo, useState } from "react";
import type { CalendarEvent } from "../types";
import { PanelState } from "./PanelState";

interface Props {
  events: CalendarEvent[];
}

function startOfDay(date: Date): Date {
  const copy = new Date(date);
  copy.setHours(0, 0, 0, 0);
  return copy;
}

function startOfWeek(date: Date): Date {
  const day = startOfDay(date);
  const offset = (day.getDay() + 6) % 7; // Monday first
  day.setDate(day.getDate() - offset);
  return day;
}

function addDays(date: Date, count: number): Date {
  const copy = new Date(date);
  copy.setDate(copy.getDate() + count);
  return copy;
}

function sameDay(a: Date, b: Date): boolean {
  return (
    a.getFullYear() === b.getFullYear() &&
    a.getMonth() === b.getMonth() &&
    a.getDate() === b.getDate()
  );
}

function timeLabel(iso: string): string {
  return new Date(iso).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" });
}

/** Week view: step through weeks, pick a day, open an event. */
export function CalendarPanel({ events }: Props) {
  const [weekStart, setWeekStart] = useState<Date>(() => startOfWeek(new Date()));
  const [dayFilter, setDayFilter] = useState<Date | null>(null);
  const [selectedId, setSelectedId] = useState<string | null>(null);

  const sorted = useMemo(
    () =>
      [...events].sort((a, b) => new Date(a.start).getTime() - new Date(b.start).getTime()),
    [events],
  );

  const weekEvents = useMemo(() => {
    const end = addDays(weekStart, 7);
    return sorted.filter((event) => {
      const start = new Date(event.start);
      return start >= weekStart && start < end;
    });
  }, [sorted, weekStart]);

  const days = Array.from({ length: 7 }, (_, index) => addDays(weekStart, index));
  const today = new Date();
  const visible = dayFilter
    ? weekEvents.filter((event) => sameDay(new Date(event.start), dayFilter))
    : weekEvents;
  const selected = sorted.find((event) => event.id === selectedId) ?? null;

  const shiftWeek = (by: number) => {
    setWeekStart((current) => addDays(current, by * 7));
    setDayFilter(null);
  };

  return (
    <section className="calendar-panel" aria-label="Calendar">
      <div className="week-strip">
        <div className="week-nav">
          <button
            type="button"
            className="button button-secondary"
            aria-label="Previous week"
            onClick={() => shiftWeek(-1)}
          >
            ‹
          </button>
          <button
            type="button"
            className="button button-secondary"
            onClick={() => {
              setWeekStart(startOfWeek(today));
              setDayFilter(null);
            }}
          >
            Today
          </button>
          <button
            type="button"
            className="button button-secondary"
            aria-label="Next week"
            onClick={() => shiftWeek(1)}
          >
            ›
          </button>
        </div>
        <div className="week-days">
          {days.map((day) => {
            const count = weekEvents.filter((event) => sameDay(new Date(event.start), day)).length;
            const isToday = sameDay(day, today);
            const isPicked = dayFilter ? sameDay(day, dayFilter) : false;
            return (
              <button
                key={day.toISOString()}
                type="button"
                className={`week-day${isToday ? " is-today" : ""}`}
                aria-pressed={isPicked}
                aria-label={`${day.toLocaleDateString([], {
                  weekday: "long",
                  month: "long",
                  day: "numeric",
                })}${count > 0 ? `, ${count} event${count === 1 ? "" : "s"}` : ""}`}
                onClick={() => setDayFilter(isPicked ? null : startOfDay(day))}
              >
                <span>{day.toLocaleDateString([], { weekday: "short" })}</span>
                <strong>{day.getDate()}</strong>
                {count > 0 && <span className="week-dot" aria-hidden="true" />}
              </button>
            );
          })}
        </div>
      </div>

      <p className="calendar-range">
        {weekStart.toLocaleDateString([], { month: "short", day: "numeric" })} –{" "}
        {addDays(weekStart, 6).toLocaleDateString([], { month: "short", day: "numeric" })}
        {dayFilter && ` · ${dayFilter.toLocaleDateString([], { weekday: "long" })}`}
      </p>

      {visible.length === 0 ? (
        <PanelState
          status="empty"
          title="No events this week"
          message="Use the arrows to look at another week."
        />
      ) : (
        <ul className="calendar-events" role="list">
          {visible.map((event) => {
            const start = new Date(event.start);
            return (
              <li key={event.id}>
                <button
                  type="button"
                  className={`calendar-event${selectedId === event.id ? " is-selected" : ""}`}
                  data-testid={`event-${event.id}`}
                  aria-pressed={selectedId === event.id}
                  onClick={() => setSelectedId(event.id)}
                >
                  <span className="event-day">
                    {start.toLocaleDateString([], { weekday: "short", day: "numeric" })}
                  </span>
                  <span className="event-time">{timeLabel(event.start)}</span>
                  <span className="event-title">{event.title}</span>
                </button>
              </li>
            );
          })}
        </ul>
      )}

      {selected && (
        <div className="event-detail" data-testid="event-detail">
          <div>
            <strong>{selected.title}</strong>
            <p>
              {new Date(selected.start).toLocaleDateString([], {
                weekday: "long",
                month: "long",
                day: "numeric",
              })}{" "}
              · {timeLabel(selected.start)}–{timeLabel(selected.end)}
            </p>
          </div>
          <button
            type="button"
            className="button button-secondary"
            onClick={() => setSelectedId(null)}
          >
            Close
          </button>
        </div>
      )}
    </section>
  );
}
