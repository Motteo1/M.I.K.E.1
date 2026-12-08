import { useEffect, useRef, useState } from "react";
import type { KeyboardEvent } from "react";
import type { ApprovalRequest } from "../types";

export interface DecisionFactors {
  password?: string;
  ui_pin?: string;
  totp_code?: string;
}

interface Props {
  request: ApprovalRequest;
  action: "approve" | "reject";
  busy?: boolean;
  error?: string | null;
  onCancel: () => void;
  onConfirm: (factors: DecisionFactors) => void;
}

const TIER_LABEL: Record<number, string> = {
  0: "Tier 0 · Auto",
  1: "Tier 1 · Quick",
  2: "Tier 2 · Standard",
  3: "Tier 3 · Escalated",
};

export function ApprovalDecisionDialog({
  request,
  action,
  busy = false,
  error,
  onCancel,
  onConfirm,
}: Props) {
  const [password, setPassword] = useState("");
  const [pin, setPin] = useState("");
  const [totp, setTotp] = useState("");
  const [localError, setLocalError] = useState<string | null>(null);
  const dialogRef = useRef<HTMLDivElement | null>(null);
  const firstFieldRef = useRef<HTMLInputElement | null>(null);
  const confirmRef = useRef<HTMLButtonElement | null>(null);

  const isApprove = action === "approve";
  const needsTier2 = isApprove && request.tier === 2;
  const needsTier3 = isApprove && request.tier >= 3;

  useEffect(() => {
    const previous = document.activeElement as HTMLElement | null;
    if (needsTier2 || needsTier3) {
      firstFieldRef.current?.focus();
    } else {
      confirmRef.current?.focus();
    }
    return () => previous?.focus?.();
  }, [needsTier2, needsTier3]);

  useEffect(() => {
    const onKeyDown = (event: globalThis.KeyboardEvent) => {
      if (event.key === "Escape" && !busy) onCancel();
    };
    document.addEventListener("keydown", onKeyDown);
    return () => document.removeEventListener("keydown", onKeyDown);
  }, [busy, onCancel]);

  const submit = () => {
    setLocalError(null);
    if (!isApprove) {
      onConfirm({});
      return;
    }
    if (needsTier3) {
      if (!password.trim()) {
        setLocalError("Enter your account password to approve this Tier 3 request.");
        return;
      }
      if (!/^\d{6}$/.test(totp.trim())) {
        setLocalError("Enter the 6-digit authenticator code to approve this Tier 3 request.");
        return;
      }
      onConfirm({ password: password.trim(), totp_code: totp.trim() });
      return;
    }
    if (needsTier2) {
      if (!password.trim() && !pin.trim()) {
        setLocalError("Enter your password or UI PIN to approve this Tier 2 request.");
        return;
      }
      onConfirm({
        ...(password.trim() ? { password: password.trim() } : {}),
        ...(pin.trim() ? { ui_pin: pin.trim() } : {}),
      });
      return;
    }
    onConfirm({});
  };

  const shownError = localError ?? error ?? null;

  const trapTab = (event: KeyboardEvent<HTMLDivElement>) => {
    if (event.key !== "Tab") return;
    const focusable = dialogRef.current?.querySelectorAll<HTMLElement>(
      'button:not([disabled]), input:not([disabled]), select:not([disabled]), textarea:not([disabled]), [href]',
    );
    if (!focusable || focusable.length === 0) return;
    const first = focusable[0];
    const last = focusable[focusable.length - 1];
    if (event.shiftKey && document.activeElement === first) {
      event.preventDefault();
      last.focus();
    } else if (!event.shiftKey && document.activeElement === last) {
      event.preventDefault();
      first.focus();
    }
  };

  return (
    <div className="dialog-backdrop">
      <div
        ref={dialogRef}
        className="dialog"
        role="dialog"
        aria-modal="true"
        aria-labelledby="approval-dialog-title"
        aria-describedby="approval-dialog-summary"
        onKeyDown={trapTab}
      >
        <header className="dialog-header">
          <div>
            <p className="eyebrow">{TIER_LABEL[request.tier] ?? `Tier ${request.tier}`}</p>
            <h2 id="approval-dialog-title">{isApprove ? "Approve request" : "Reject request"}</h2>
          </div>
          <span className="action-type">{request.action_type}</span>
        </header>

        <p className="dialog-summary" id="approval-dialog-summary">
          {request.summary}
        </p>

        {!isApprove && (
          <p className="dialog-note">Rejecting is final for this request. You can ask Mike to propose it again.</p>
        )}

        {needsTier3 && (
          <p className="dialog-note">
            Tier 3 needs both your account password and a current authenticator code.
          </p>
        )}

        {needsTier2 && (
          <p className="dialog-note">Tier 2 needs one re-prompt factor: password or UI PIN.</p>
        )}

        {(needsTier2 || needsTier3) && (
          <div className="dialog-fields">
            <label>
              Account password
              <input
                ref={firstFieldRef}
                type="password"
                autoComplete="current-password"
                value={password}
                onChange={(event) => setPassword(event.target.value)}
              />
            </label>
            {needsTier2 && (
              <label>
                UI PIN
                <input
                  type="password"
                  inputMode="numeric"
                  autoComplete="off"
                  value={pin}
                  onChange={(event) => setPin(event.target.value)}
                />
              </label>
            )}
            {needsTier3 && (
              <label>
                Authenticator code
                <input
                  inputMode="numeric"
                  autoComplete="one-time-code"
                  maxLength={6}
                  value={totp}
                  onChange={(event) => setTotp(event.target.value)}
                />
              </label>
            )}
          </div>
        )}

        {shownError && (
          <p className="dialog-error" role="alert">
            {shownError}
          </p>
        )}

        <footer className="dialog-actions">
          <button type="button" className="button button-secondary" onClick={onCancel} disabled={busy}>
            Cancel
          </button>
          <button
            ref={confirmRef}
            type="button"
            className={`button ${isApprove ? "" : "button-danger"}`}
            onClick={submit}
            disabled={busy}
          >
            {busy ? "Working…" : isApprove ? "Approve request" : "Reject request"}
          </button>
        </footer>
      </div>
    </div>
  );
}
