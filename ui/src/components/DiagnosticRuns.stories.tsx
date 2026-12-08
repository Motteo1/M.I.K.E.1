import type { Meta, StoryObj } from "@storybook/react";
import { DiagnosticRuns } from "./DiagnosticRuns";

const meta: Meta<typeof DiagnosticRuns> = { component: DiagnosticRuns };
export default meta;

export const WithRuns: StoryObj<typeof DiagnosticRuns> = {
  args: {
    status: "ready",
    onRun: () => {},
    onRefresh: () => {},
    runs: [
      {
        id: "d1",
        trigger: "manual",
        services_scanned: ["api", "worker"],
        scanners_run: ["lint", "dependencies"],
        started_at: "2026-09-18T09:00:00Z",
        completed_at: "2026-09-18T09:00:03Z",
        total_findings: 2,
        critical_findings: 1,
        overall_status: "degraded",
      },
      {
        id: "d2",
        trigger: "scheduled",
        services_scanned: ["api"],
        scanners_run: ["lint"],
        started_at: "2026-09-18T08:00:00Z",
        completed_at: "2026-09-18T08:00:02Z",
        total_findings: 0,
        critical_findings: 0,
        overall_status: "healthy",
      },
    ],
  },
};

export const Empty: StoryObj<typeof DiagnosticRuns> = {
  args: { runs: [], status: "ready", onRun: () => {}, onRefresh: () => {} },
};
