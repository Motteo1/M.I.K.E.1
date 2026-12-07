import { useState } from "react";
import type { FormEvent } from "react";
import { ApiError, login } from "../api";

interface Props {
  onAuthenticated: () => void;
}

/**
 * Sign-in gate for the JWT-protected API.
 *
 * The framework has no anonymous read paths, so the SPA cannot call anything
 * until it holds a token. The TOTP field only appears once the server says
 * the account needs a second factor (401 + X-Requires-Totp).
 */
export function LoginScreen({ onAuthenticated }: Props) {
  const [username, setUsername] = useState("");
  const [password, setPassword] = useState("");
  const [totpCode, setTotpCode] = useState("");
  const [needsTotp, setNeedsTotp] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  const submit = async (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    if (busy) return;
    setBusy(true);
    setError(null);
    try {
      await login(username.trim(), password, needsTotp ? totpCode.trim() : undefined);
      onAuthenticated();
    } catch (err) {
      if (err instanceof ApiError && err.requiresTotp) {
        setNeedsTotp(true);
        setError("Enter the 6-digit code from your authenticator app.");
      } else if (err instanceof ApiError && err.status === 401) {
        setError(
          needsTotp
            ? "Invalid username, password or authenticator code."
            : "Invalid username or password.",
        );
      } else if (err instanceof ApiError && err.status === 429) {
        setError("Too many attempts. Try again in a few minutes.");
      } else {
        setError("Cannot reach the Mike API. Check that the stack is running.");
      }
    } finally {
      setBusy(false);
    }
  };

  return (
    <main className="app login-screen">
      <form className="login-card" aria-label="Sign in" onSubmit={(e) => void submit(e)}>
        <h1>Mike</h1>
        <p className="login-hint">Sign in to your local assistant.</p>
        <label>
          Username
          <input
            name="username"
            autoComplete="username"
            value={username}
            onChange={(e) => setUsername(e.target.value)}
            required
          />
        </label>
        <label>
          Password
          <input
            name="password"
            type="password"
            autoComplete="current-password"
            value={password}
            onChange={(e) => setPassword(e.target.value)}
            required
          />
        </label>
        {needsTotp && (
          <label>
            Authenticator code
            <input
              name="totp_code"
              inputMode="numeric"
              autoComplete="one-time-code"
              maxLength={6}
              value={totpCode}
              onChange={(e) => setTotpCode(e.target.value)}
              required
            />
          </label>
        )}
        {error && (
          <p className="login-error" role="alert">
            {error}
          </p>
        )}
        <button type="submit" disabled={busy || !username.trim() || !password}>
          {busy ? "Signing in…" : "Sign in"}
        </button>
      </form>
    </main>
  );
}
