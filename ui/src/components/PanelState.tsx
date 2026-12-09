import { Skeleton } from "./Skeleton";

interface Props {
  status: "loading" | "error" | "empty";
  title?: string;
  message?: string;
  onRetry?: () => void;
  action?: { label: string; onClick: () => void };
}

/**
 * One consistent loading / empty / error surface for every data-backed panel.
 * Loading is polite; errors are announced immediately.
 */
export function PanelState({ status, title, message, onRetry, action }: Props) {
  if (status === "loading") {
    return (
      <div className="panel-state panel-state-loading" role="status">
        <Skeleton rows={3} />
        <span className="sr-only">{title ?? "Loading…"}</span>
      </div>
    );
  }

  if (status === "error") {
    return (
      <div className="panel-state panel-state-error" role="alert">
        <div>
          <strong>{title ?? "Could not load this panel"}</strong>
          {message && <p>{message}</p>}
        </div>
        {onRetry && (
          <button type="button" className="button button-secondary" onClick={onRetry}>
            Retry
          </button>
        )}
      </div>
    );
  }

  return (
    <div className="panel-state panel-state-empty" role="status">
      <div>
        <strong>{title ?? "Nothing here yet"}</strong>
        {message && <p>{message}</p>}
      </div>
      {action && (
        <button type="button" className="button button-secondary" onClick={action.onClick}>
          {action.label}
        </button>
      )}
    </div>
  );
}
