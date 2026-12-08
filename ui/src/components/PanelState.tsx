interface Props {
  status: "loading" | "error" | "empty";
  title?: string;
  message?: string;
  onRetry?: () => void;
}

/**
 * One consistent loading / empty / error surface for every data-backed panel.
 * Loading is polite; errors are announced immediately.
 */
export function PanelState({ status, title, message, onRetry }: Props) {
  if (status === "loading") {
    return (
      <div className="panel-state panel-state-loading" role="status">
        <span className="spinner" aria-hidden="true" />
        <span>{title ?? "Loading…"}</span>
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
    </div>
  );
}
