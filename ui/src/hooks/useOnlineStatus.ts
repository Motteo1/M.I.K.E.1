import { useEffect, useState } from "react";

function currentStatus(): boolean {
  return typeof navigator === "undefined" ? true : navigator.onLine;
}

/** Tracks the browser's connectivity state for the offline banner. */
export function useOnlineStatus(): boolean {
  const [online, setOnline] = useState(currentStatus);

  useEffect(() => {
    const onOnline = () => setOnline(true);
    const onOffline = () => setOnline(false);
    window.addEventListener("online", onOnline);
    window.addEventListener("offline", onOffline);
    return () => {
      window.removeEventListener("online", onOnline);
      window.removeEventListener("offline", onOffline);
    };
  }, []);

  return online;
}
