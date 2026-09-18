import type { TraceRecord } from "../types";

interface Props {
  traces: TraceRecord[];
  userTier: number;
}

const LEVELS = ["debug", "info", "warn", "error"] as const;

export function DebugPanel({ traces, userTier }: Props) {
  if (userTier < 3) {
    return (
      <section className="debug-panel" aria-label="Debug">
        <p className="restricted">Debug access restricted to Tier 3 (escalated) users.</p>
      </section>
    );
  }
  return (
    <section className="debug-panel" aria-label="Debug">
      <label>
        Log level
        <select aria-label="Log level" defaultValue="info">
          {LEVELS.map((l) => (
            <option key={l} value={l}>{l}</option>
          ))}
        </select>
      </label>
      <ul role="list">
        {traces.map((t) => (
          <li key={t.id} data-testid={`trace-${t.id}`} className={`trace level-${t.level}`}>
            <span className="trace-level">{t.level}</span>
            <span className="trace-service">{t.service}</span>
            <span className="trace-event">{t.event}</span>
          </li>
        ))}
      </ul>
    </section>
  );
}
