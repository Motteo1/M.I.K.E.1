// No hardcoded URLs (P2-T21 acceptance): same-origin default behind the
// reverse proxy; override with build-time env for local dev against a
// directly exposed API Gateway.
//
// Every versioned endpoint is addressed relative to API_BASE ("/v1/tasks"),
// because the gateway mounts them under /api/v1/*. Auth endpoints are mounted
// at the gateway root (/auth/*) and proxied by Caddy alongside /api/*.
export const API_BASE: string =
  (import.meta.env.VITE_API_BASE as string | undefined) ?? "/api";

const AUTH_BASE = "";

const ACCESS_KEY = "mike.access_token";
const REFRESH_KEY = "mike.refresh_token";

/** Fired when the session can no longer be recovered (refresh failed). */
export const UNAUTHORIZED_EVENT = "mike:unauthorized";

export class ApiError extends Error {
  readonly status: number;
  readonly requiresTotp: boolean;

  constructor(status: number, message: string, requiresTotp = false) {
    super(message);
    this.name = "ApiError";
    this.status = status;
    this.requiresTotp = requiresTotp;
  }
}

export interface TokenPair {
  access_token: string;
  refresh_token: string;
  token_type?: string;
  expires_in?: number;
  requires_totp_setup?: boolean;
  totp_provisioning_uri?: string | null;
}

function storage(): Storage | null {
  try {
    return typeof localStorage === "undefined" ? null : localStorage;
  } catch {
    // Private mode / blocked storage: the session stays in-memory only.
    return null;
  }
}

export function getAccessToken(): string | null {
  return storage()?.getItem(ACCESS_KEY) ?? null;
}

export function getRefreshToken(): string | null {
  return storage()?.getItem(REFRESH_KEY) ?? null;
}

export function setTokens(access: string, refresh?: string | null): void {
  const store = storage();
  if (!store) return;
  store.setItem(ACCESS_KEY, access);
  if (refresh) store.setItem(REFRESH_KEY, refresh);
}

export function clearTokens(): void {
  const store = storage();
  if (!store) return;
  store.removeItem(ACCESS_KEY);
  store.removeItem(REFRESH_KEY);
}

export function isAuthenticated(): boolean {
  return getAccessToken() !== null;
}

async function readError(res: Response, path: string): Promise<ApiError> {
  let detail = `API ${res.status}: ${path}`;
  try {
    const body = (await res.json()) as { detail?: unknown };
    if (typeof body?.detail === "string" && body.detail) detail = body.detail;
  } catch {
    // Non-JSON error body: keep the status line.
  }
  return new ApiError(res.status, detail, res.headers.get("X-Requires-Totp") === "true");
}

async function request<T>(
  url: string,
  init?: RequestInit,
  accessToken?: string | null,
): Promise<T> {
  const headers = new Headers(init?.headers);
  if (init?.body && !headers.has("Content-Type")) {
    headers.set("Content-Type", "application/json");
  }
  if (accessToken) headers.set("Authorization", `Bearer ${accessToken}`);
  const res = await fetch(url, { ...init, headers });
  if (!res.ok) throw await readError(res, url);
  if (res.status === 204) return undefined as T;
  return (await res.json()) as T;
}

async function refreshSession(): Promise<boolean> {
  const refreshToken = getRefreshToken();
  if (!refreshToken) return false;
  try {
    const pair = await request<TokenPair>(`${AUTH_BASE}/auth/refresh`, {
      method: "POST",
      body: JSON.stringify({ refresh_token: refreshToken }),
    });
    setTokens(pair.access_token, pair.refresh_token);
    return true;
  } catch {
    return false;
  }
}

/** Exchange credentials for a token pair and persist it. */
export async function login(
  username: string,
  password: string,
  totpCode?: string,
): Promise<TokenPair> {
  const body: Record<string, string> = { username, password };
  if (totpCode) body.totp_code = totpCode;
  const pair = await request<TokenPair>(`${AUTH_BASE}/auth/login`, {
    method: "POST",
    body: JSON.stringify(body),
  });
  setTokens(pair.access_token, pair.refresh_token);
  return pair;
}

export function logout(): void {
  clearTokens();
}

function notifyUnauthorized(): void {
  if (typeof window !== "undefined") {
    window.dispatchEvent(new Event(UNAUTHORIZED_EVENT));
  }
}

/**
 * Authenticated fetch for root-mounted routes (``/auth/*``), not ``/api``.
 * Used by the Telegram link card; 401 refresh stays with ``apiFetch``.
 */
export async function rootFetch<T>(path: string, init?: RequestInit): Promise<T> {
  return request<T>(`${AUTH_BASE}${path}`, init, getAccessToken());
}

/**
 * Authenticated JSON fetch.
 *
 * Sends the stored bearer token, and on a 401 refreshes the pair once and
 * retries. If refresh fails the session is cleared and UNAUTHORIZED_EVENT is
 * dispatched so the app can return to the sign-in screen.
 */
export async function apiFetch<T>(path: string, init?: RequestInit): Promise<T> {
  const url = `${API_BASE}${path}`;
  try {
    return await request<T>(url, init, getAccessToken());
  } catch (err) {
    if (!(err instanceof ApiError) || err.status !== 401) throw err;
    if (!(await refreshSession())) {
      clearTokens();
      notifyUnauthorized();
      throw err;
    }
    try {
      return await request<T>(url, init, getAccessToken());
    } catch (retryErr) {
      clearTokens();
      notifyUnauthorized();
      throw retryErr;
    }
  }
}
