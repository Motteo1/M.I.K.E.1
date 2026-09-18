import type { AnalyticsResponse } from "../types";

interface Props {
  data: AnalyticsResponse;
}

export function AnalyticsCharts({ data }: Props) {
  const max = Math.max(...data.points.map((p) => p.value), 1);
  return (
    <section className="analytics" aria-label={`Analytics: ${data.metric}`}>
      <h3>{data.metric}</h3>
      <div className="bars" role="img" aria-label={`${data.metric} trend`}>
        {data.points.map((p) => {
          const height = Math.round((p.value / max) * 100);
          return (
            <div key={p.date} className="bar-col">
              <div
                className="bar"
                data-testid={`bar-${p.date}`}
                data-height={height}
                style={{ height: `${height}%` }}
              />
              <span className="bar-date">{p.date}</span>
            </div>
          );
        })}
      </div>
    </section>
  );
}
