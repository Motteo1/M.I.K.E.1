import { useEffect, useRef, useState } from "react";

interface Props {
  onSearch: (query: string) => void;
}

const DEBOUNCE_MS = 300;

export function FeedbackSearch({ onSearch }: Props) {
  const [query, setQuery] = useState("");
  const timer = useRef<ReturnType<typeof setTimeout> | null>(null);

  useEffect(() => {
    if (timer.current) clearTimeout(timer.current);
    timer.current = setTimeout(() => {
      const q = query.trim();
      if (q) onSearch(q);
    }, DEBOUNCE_MS);
    return () => {
      if (timer.current) clearTimeout(timer.current);
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [query]);

  return (
    <div className="feedback-search">
      <input
        type="search"
        role="searchbox"
        value={query}
        onChange={(e) => setQuery(e.target.value)}
        placeholder="Search feedback…"
        aria-label="Search feedback"
      />
    </div>
  );
}
