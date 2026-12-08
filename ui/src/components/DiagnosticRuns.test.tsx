import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { DiagnosticRuns } from "./DiagnosticRuns";
import type { DiagnosticRun } from "../types";

const runs: DiagnosticRun[] = [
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
];

describe("DiagnosticRuns", () => {
  it("renders the latest runs with their status and counts", () => {
    render(
      <DiagnosticRuns runs={runs} status="ready" onRun={() => {}} onRefresh={() => {}} />,
    );

    expect(screen.getByTestId("diagnostic-d1")).toHaveTextContent("degraded");
    expect(screen.getByTestId("diagnostic-d1")).toHaveTextContent("2 findings");
    expect(screen.getByTestId("diagnostic-d1")).toHaveTextContent("1 critical");
  });

  it("starts a run and refreshes the list", async () => {
    const onRun = vi.fn();
    const onRefresh = vi.fn();
    render(
      <DiagnosticRuns runs={runs} status="ready" onRun={onRun} onRefresh={onRefresh} />,
    );

    await userEvent.click(screen.getByRole("button", { name: /run diagnostic/i }));
    await userEvent.click(screen.getByRole("button", { name: /refresh/i }));

    expect(onRun).toHaveBeenCalledTimes(1);
    expect(onRefresh).toHaveBeenCalledTimes(1);
  });

  it("shows the empty state before the first run", () => {
    render(
      <DiagnosticRuns runs={[]} status="ready" onRun={() => {}} onRefresh={() => {}} />,
    );

    expect(screen.getByText(/no diagnostic runs yet/i)).toBeInTheDocument();
  });
});
