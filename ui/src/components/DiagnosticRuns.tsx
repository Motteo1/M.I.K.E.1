import type { DiagnosticRun } from "../types";
import { PanelState } from "./PanelState";

interface Props {
  runs: DiagnosticRun[];
  status: "loading" | "ready" | "error";
  error?: string | null;
  busy?: boolean;
  onRun: () => void;
  onRefresh: () => void;
}

function when(iso: string | null | undefined): string {
  return iso ? new Date(iso).toLocaleString([], { dateStyle: "medium", timeStyle: "short" }) : "—";
}

export function DiagnosticRuns({
  runs,
  status,
  error,
  busy = false,
  onRun,
  onRefresh,
}: Props) {
  return (
    <section className="diagnostic-runs" aria-label="Diagnostic runs">
      <div className="conversation-heading">
        <h3>Diagnostic runs</h3>
        <div className="runner-actions">
          <button type="button" className="button button-secondary" onClick={onRefresh} disabled={busy}>
            Refresh
          </button>
          <button type="button" className="button" onClick={onRun} disabled={busy}>
            {busy ? "Starting…" : "Run diagnostic"}
          </button>
        </div>
      </div>

      {status === "loading" && runs.length === 0 ? (
        <PanelState status="loading" title="Loading diagnostic runs…" />
      ) : status === "error" ? (
        <PanelState
          status="error"
          title="Could not load diagnostic runs"
          message={error ?? undefined}
          onRetry={onRefresh}
        />
      ) : runs.length === 0 ? (
        <PanelState
          status="empty"
          title="No diagnostic runs yet"
          message="Start a manual scan to record the first run."
        />
      ) : (
        <ul className="diagnostic-list">
          {runs.map((run) => (
            <li key={run.id} data-testid={`diagnostic-${run.id}`}>
              <span className={`diagnostic-status status-${run.overall_status}`}>
                {run.overall_status}
              </span>
              <span className="diagnostic-meta">
                {when(run.started_at)} · {run.trigger}
              </span>
              <span className="diagnostic-counts">
                {run.total_findings} finding{run.total_findings === 1 ? "" : "s"}
                {run.critical_findings > 0 ? ` · ${run.critical_findings} critical` : ""}
              </span>
              <span className="diagnostic-scanners">{run.scanners_run.join(", ") || "no scanners"}</span>
            </li>
          ))}
        </ul>
      )}
    </section>
  );
}
