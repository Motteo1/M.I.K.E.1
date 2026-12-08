import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { CodeReviewRunner } from "./CodeReviewRunner";
import type { CodeReviewResult } from "../types";

const result: CodeReviewResult = {
  review_id: "r1",
  tool_id: "tool-1",
  commit_hash: "0123456789abcdef",
  reviewer: "offline-rules",
  overall_score: 82,
  findings: [
    {
      severity: "high",
      file: "app.py",
      line: 12,
      title: "Off-by-one index",
      recommendation: "Use the slice bound directly.",
    },
  ],
  severity_distribution: { high: 1 },
  summary: "One high-severity finding.",
};

describe("CodeReviewRunner", () => {
  it("submits the tool id and optional job id", async () => {
    const onRun = vi.fn();
    render(<CodeReviewRunner result={null} onRun={onRun} />);

    await userEvent.type(screen.getByLabelText(/tool id/i), "tool-1");
    await userEvent.type(screen.getByLabelText(/builder job id/i), "job-9");
    await userEvent.click(screen.getByRole("button", { name: /run review/i }));

    expect(onRun).toHaveBeenCalledWith({ toolId: "tool-1", jobId: "job-9" });
  });

  it("requires a tool id before running", async () => {
    const onRun = vi.fn();
    render(<CodeReviewRunner result={null} onRun={onRun} />);

    await userEvent.click(screen.getByRole("button", { name: /run review/i }));

    expect(onRun).not.toHaveBeenCalled();
    expect(screen.getByRole("alert")).toHaveTextContent(/tool uuid/i);
  });

  it("renders the score, summary and findings", () => {
    render(<CodeReviewRunner result={result} onRun={() => {}} />);

    expect(screen.getByTestId("review-score")).toHaveTextContent("82");
    expect(screen.getByText("One high-severity finding.")).toBeInTheDocument();
    expect(screen.getByText(/Off-by-one index/)).toBeInTheDocument();
  });
});
