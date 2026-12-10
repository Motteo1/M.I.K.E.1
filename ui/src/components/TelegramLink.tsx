import { useCallback, useEffect, useState } from "react";
import { rootFetch } from "../api";

interface LinkStatus {
  linked: boolean;
  chat_id: number | null;
  pin_set: boolean;
}

interface LinkCode {
  code: string;
  expires_at: string;
}

function expiryLabel(iso: string): string {
  return new Date(iso).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" });
}

/** Settings → Telegram: link status and one-time code. */
export function TelegramLink() {
  const [status, setStatus] = useState<LinkStatus | null>(null);
  const [code, setCode] = useState<LinkCode | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const load = useCallback(async () => {
    try {
      setStatus(await rootFetch<LinkStatus>("/auth/telegram"));
      setError(null);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Could not read the link state");
    }
  }, []);

  useEffect(() => {
    void load();
  }, [load]);

  const create = async () => {
    setBusy(true);
    setError(null);
    try {
      setCode(await rootFetch<LinkCode>("/auth/telegram/link-code", { method: "POST" }));
      await load();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Could not create a link code");
    } finally {
      setBusy(false);
    }
  };

  return (
    <section className="telegram-link">
      <div className="card-heading">
        <div>
          <p className="eyebrow">Channel</p>
          <h3>Telegram</h3>
        </div>
        <span className={`status-pill${status?.linked ? "" : " status-pill-offline"}`}>
          {status?.linked ? "Linked" : "Not linked"}
        </span>
      </div>

      <p className="panel-hint">
        Create a code here, then send <code>/link &lt;code&gt;</code> to your bot in
        Telegram. The code works once and expires after ten minutes.
      </p>

      <div className="quick-actions">
        <button type="button" className="button" onClick={() => void create()} disabled={busy}>
          {busy ? "Creating…" : "Create link code"}
        </button>
      </div>

      {code && (
        <div className="link-code-box" data-testid="link-code">
          <span className="link-code">{code.code}</span>
          <span className="panel-hint">Expires at {expiryLabel(code.expires_at)}</span>
        </div>
      )}

      {status?.linked && (
        <p className="panel-hint">
          This account is bound to chat {status.chat_id}. Telegram PIN:{" "}
          {status.pin_set ? "set" : "not set — send /pin 1234 to the bot"}.
        </p>
      )}

      {error && (
        <p className="form-error" role="alert">
          {error}
        </p>
      )}
    </section>
  );
}
