import type { Meta, StoryObj } from "@storybook/react";
import { CodeReviewRunner } from "./CodeReviewRunner";

const meta: Meta<typeof CodeReviewRunner> = { component: CodeReviewRunner };
export default meta;

export const Empty: StoryObj<typeof CodeReviewRunner> = {
  args: { result: null, onRun: () => {} },
};

export const WithFindings: StoryObj<typeof CodeReviewRunner> = {
  args: {
    onRun: () => {},
    result: {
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
        {
          severity: "low",
          file: "README.md",
          line: 4,
          title: "Missing setup note",
          recommendation: "Document the local gateway command.",
        },
      ],
      severity_distribution: { high: 1, low: 1 },
      summary: "Two findings, one high severity.",
    },
  },
};
