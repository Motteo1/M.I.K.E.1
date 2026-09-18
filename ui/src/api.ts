// No hardcoded URLs (P2-T21 acceptance): same-origin default behind the
// reverse proxy; override with build-time env for local dev against a
// directly exposed API Gateway.
export const API_BASE: string =
  (import.meta.env.VITE_API_BASE as string | undefined) ?? "/api";

export async function apiFetch<T>(
  path: string,
  init?: RequestInit,
): Promise<T> {
  const res = await fetch(`${API_BASE}${path}`, {
    headers: { "Content-Type": "application/json", ...init?.headers },
    ...init,
  });
  if (!res.ok) {
    throw new Error(`API ${res.status}: ${path}`);
  }
  return (await res.json()) as T;
}
