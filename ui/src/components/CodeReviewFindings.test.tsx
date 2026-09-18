import { render, screen, within } from "@testing-library/react";
import { CodeReviewFindings } from "./CodeReviewFindings";
import type { CodeReviewFinding } from "../types";

const findings: CodeReviewFinding[] = [
  { id: "f1", file: "api.py", line: 10, severity: "high", message: "SQL injection risk" },
  { id: "f2", file: "api.py", line: 22, severity: "low", message: "Naming style" },
];

describe("CodeReviewFindings", () => {
  it("groups findings by severity", () => {
    render(<CodeReviewFindings findings={findings} />);
    const high = screen.getByTestId("severity-high");
    expect(within(high).getByText("SQL injection risk")).toBeInTheDocument();
    const low = screen.getByTestId("severity-low");
    expect(within(low).getByText("Naming style")).toBeInTheDocument();
  });
});
