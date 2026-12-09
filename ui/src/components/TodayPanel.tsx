import type { CalendarEvent } from "../types";
import { PanelState } from "./PanelState";

interface Props {
  pendingApprovals: number;
  openTasks: number;
  events: CalendarEvent[];
  conflicts: number;
  loading: boolean;
  onNavigate: (id: string) => void;
}

function timeLabel(iso: string): string {
  return new Date(iso).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" });
}

function formatDay(iso: string): string {
  return new Date(iso).toLocaleDateString([], { weekday: "short", month: "short", day: "numeric" });
}

export function TodayPanel({
  pendingApprovals,
  openTasks,
  events,
  conflicts,
  loading,
  onNavigate,
}: Props) {
  const upcoming = [...events]
    .filter((event) => new Date(event.start).getTime() >= Date.now())
    .sort((a, b) => new Date(a.start).getTime() - new Date(b.start).getTime())
    .slice(0, 4);

  const value = (count: number) => (loading ? "…" : String(count));

  return (
    <div className="panel-stack">
      <div className="page-heading">
        <div>
          <p className="eyebrow">Overview</p>
          <h2>Today</h2>
          <p className="page-subtitle">Everything that needs your attention, in one place.</p>
        </div>
      </div>

      <div className="today-layout">
        <div className="today-main">
          <div className="stat-grid">
            <button type="button" className="stat-card" onClick={() => onNavigate("approvals")}>
              <span className="stat-value">{value(pendingApprovals)}</span>
              <span className="stat-label">Approvals waiting</span>
              <span className="stat-link">Review →</span>
            </button>
            <button type="button" className="stat-card" onClick={() => onNavigate("tasks")}>
              <span className="stat-value">{value(openTasks)}</span>
              <span className="stat-label">Open tasks</span>
              <span className="stat-link">View tasks →</span>
            </button>
            <button type="button" className="stat-card" onClick={() => onNavigate("calendar")}>
              <span className={`stat-value ${conflicts > 0 ? "stat-value-warn" : ""}`}>{value(conflicts)}</span>
              <span className="stat-label">Schedule conflicts</span>
              <span className="stat-link">Open calendar →</span>
            </button>
            <button type="button" className="stat-card" onClick={() => onNavigate("chat")}>
              <span className="stat-value">Ask</span>
              <span className="stat-label">Talk to Mike</span>
              <span className="stat-link">Start a chat →</span>
            </button>
          </div>

          <section className="card">
            <div className="card-heading">
              <div>
                <p className="eyebrow">Shortcuts</p>
                <h3>Go somewhere useful</h3>
              </div>
            </div>
            <div className="quick-actions">
              <button type="button" className="button button-secondary" onClick={() => onNavigate("chat")}>
                New conversation
              </button>
              <button type="button" className="button button-secondary" onClick={() => onNavigate("tasks")}>
                Plan the day
              </button>
              <button type="button" className="button button-secondary" onClick={() => onNavigate("knowledge")}>
                Browse knowledge
              </button>
              <button type="button" className="button button-secondary" onClick={() => onNavigate("insights")}>
                See insights
              </button>
            </div>
          </section>
        </div>

        <section className="card today-agenda">
          <div className="card-heading">
            <div>
              <p className="eyebrow">Schedule</p>
              <h3>Next up</h3>
            </div>
            <button type="button" className="button button-secondary" onClick={() => onNavigate("calendar")}>
              Full calendar
            </button>
          </div>
          {upcoming.length === 0 ? (
            <PanelState
              status="empty"
              title="Nothing on the calendar"
              message="Upcoming events from the calendar will appear here."
            />
          ) : (
            <ul className="upcoming-list">
              {upcoming.map((event) => (
                <li key={event.id}>
                  <span className="upcoming-date">{formatDay(event.start)}</span>
                  <span className="upcoming-time">{timeLabel(event.start)}</span>
                  <span className="upcoming-title">{event.title}</span>
                </li>
              ))}
            </ul>
          )}
        </section>
      </div>
    </div>
  );
}
