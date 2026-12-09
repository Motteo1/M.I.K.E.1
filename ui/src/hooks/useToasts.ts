import { useCallback, useEffect, useRef, useState } from "react";

export type ToastTone = "info" | "success" | "error";

export interface Toast {
  id: number;
  message: string;
  tone: ToastTone;
}

/**
 * Small in-app message queue. Each message dismisses itself, or the user
 * can close it. Writes never depend on a toast succeeding.
 */
export function useToasts(timeoutMs = 4200) {
  const [toasts, setToasts] = useState<Toast[]>([]);
  const nextId = useRef(1);
  const timers = useRef<number[]>([]);

  const dismiss = useCallback((id: number) => {
    setToasts((current) => current.filter((toast) => toast.id !== id));
  }, []);

  const notify = useCallback(
    (message: string, tone: ToastTone = "info") => {
      const id = nextId.current;
      nextId.current += 1;
      setToasts((current) => [...current, { id, message, tone }]);
      const timer = window.setTimeout(() => dismiss(id), timeoutMs);
      timers.current.push(timer);
    },
    [dismiss, timeoutMs],
  );

  useEffect(
    () => () => {
      for (const timer of timers.current) window.clearTimeout(timer);
      timers.current = [];
    },
    [],
  );

  return { toasts, notify, dismiss };
}
