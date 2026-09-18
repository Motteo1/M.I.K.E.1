import { render, screen } from "@testing-library/react";
import { DebugPanel } from "./DebugPanel";
import type { TraceRecord } from "../types";

const traces: TraceRecord[] = [
  { id: "t1", service: "api-gateway", level: "error", event: "upstream timeout", timestamp: "2026-09-18T00:00:00Z" },
  { id: "t2", service: "kb-service", level: "info", event: "retrieve ok", timestamp: "2026-09-18T00:00:01Z" },
];

describe("DebugPanel", () => {
  it("denies access to non-Tier-3 users", () => {
    render(<DebugPanel traces={traces} userTier={2} />);
    expect(screen.getByText(/restricted/i)).toBeInTheDocument();
    expect(screen.queryByText("upstream timeout")).not.toBeInTheDocument();
  });

  it("shows traces and log-level control for Tier-3 users", () => {
    render(<DebugPanel traces={traces} userTier={3} />);
    expect(screen.getByText("upstream timeout")).toBeInTheDocument();
    expect(screen.getByLabelText(/log level/i)).toBeInTheDocument();
  });
});
