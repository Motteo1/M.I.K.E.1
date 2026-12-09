import { useEffect } from "react";

interface Props {
  onClose: () => void;
}

const KEYS: [string, string][] = [
  ["1 – 9, 0", "Open a section, in tab order"],
  ["R", "Refresh all data"],
  ["?", "Show or hide this list"],
  ["Esc", "Close this list or a dialog"],
  ["← →", "Move between tabs when a tab has focus"],
];

/** Keyboard cheat sheet. Esc and a backdrop click close it. */
export function ShortcutHelp({ onClose }: Props) {
  useEffect(() => {
    const onKeyDown = (event: KeyboardEvent) => {
      if (event.key === "Escape") onClose();
    };
    document.addEventListener("keydown", onKeyDown);
    return () => document.removeEventListener("keydown", onKeyDown);
  }, [onClose]);

  return (
    <div className="dialog-backdrop" onClick={onClose}>
      <div
        className="dialog shortcut-dialog"
        role="dialog"
        aria-modal="true"
        aria-labelledby="shortcut-title"
        onClick={(event) => event.stopPropagation()}
      >
        <header className="dialog-header">
          <div>
            <p className="eyebrow">Help</p>
            <h2 id="shortcut-title">Keyboard shortcuts</h2>
          </div>
        </header>
        <dl className="shortcut-list">
          {KEYS.map(([keys, action]) => (
            <div key={keys} className="shortcut-row">
              <dt>{keys}</dt>
              <dd>{action}</dd>
            </div>
          ))}
        </dl>
        <footer className="dialog-actions">
          <button type="button" className="button button-secondary" onClick={onClose}>
            Close
          </button>
        </footer>
      </div>
    </div>
  );
}
