interface Props {
  rows?: number;
}

/** Grey placeholder rows for a panel that is still loading. */
export function Skeleton({ rows = 3 }: Props) {
  return (
    <div className="skeleton-list" aria-hidden="true">
      {Array.from({ length: rows }, (_, index) => (
        <span
          key={index}
          className="skeleton-row"
          style={{ width: `${100 - index * 14}%` }}
        />
      ))}
    </div>
  );
}
