import { useCallback, useEffect, useState } from "react";
import { apiFetch } from "../api";

export type ApiDataStatus = "loading" | "ready" | "error";

export interface ApiData<T> {
  data: T;
  status: ApiDataStatus;
  error: string | null;
  reload: () => void;
}

/**
 * Small read-only data hook: fetch once on mount, expose loading/error state,
 * and allow a manual retry. Auth refresh and 401 handling stay in apiFetch.
 */
export function useApiData<T>(path: string, initial: T, enabled = true): ApiData<T> {
  const [data, setData] = useState<T>(initial);
  const [status, setStatus] = useState<ApiDataStatus>(enabled ? "loading" : "ready");
  const [error, setError] = useState<string | null>(null);
  const [version, setVersion] = useState(0);

  useEffect(() => {
    if (!enabled) {
      setStatus("ready");
      return;
    }
    let cancelled = false;
    setStatus("loading");
    setError(null);
    apiFetch<T>(path)
      .then((result) => {
        if (!cancelled) {
          setData(result);
          setStatus("ready");
        }
      })
      .catch((err: unknown) => {
        if (!cancelled) {
          setStatus("error");
          setError(err instanceof Error ? err.message : "Request failed");
        }
      });
    return () => {
      cancelled = true;
    };
  }, [path, enabled, version]);

  const reload = useCallback(() => setVersion((current) => current + 1), []);

  return { data, status, error, reload };
}
