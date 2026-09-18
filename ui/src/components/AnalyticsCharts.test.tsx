import { render, screen } from "@testing-library/react";
import { AnalyticsCharts } from "./AnalyticsCharts";
import type { AnalyticsResponse } from "../types";

describe("AnalyticsCharts", () => {
  it("renders one bar per trend point, proportional to value", () => {
    const data: AnalyticsResponse = {
      metric: "approvals",
      points: [
        { date: "2026-09-16", value: 10 },
        { date: "2026-09-17", value: 20 },
      ],
    };
    render(<AnalyticsCharts data={data} />);
    const bars = screen.getAllByTestId(/^bar-/);
    expect(bars).toHaveLength(2);
    const h1 = Number(bars[0].getAttribute("data-height"));
    const h2 = Number(bars[1].getAttribute("data-height"));
    expect(h2).toBeGreaterThan(h1);
    expect(h1).toBeGreaterThanOrEqual(0);
    expect(h2).toBeLessThanOrEqual(100);
  });
});
