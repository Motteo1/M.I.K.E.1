import type { Meta, StoryObj } from "@storybook/react";
import { AnalyticsCharts } from "./AnalyticsCharts";

const meta: Meta<typeof AnalyticsCharts> = { component: AnalyticsCharts };
export default meta;

export const WeeklyApprovals: StoryObj<typeof AnalyticsCharts> = {
  args: {
    data: {
      metric: "approvals",
      points: [
        { date: "2026-09-12", value: 8 },
        { date: "2026-09-13", value: 14 },
        { date: "2026-09-14", value: 11 },
        { date: "2026-09-15", value: 20 },
      ],
    },
  },
};
