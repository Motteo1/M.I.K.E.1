import type { Meta, StoryObj } from "@storybook/react";
import { CodeReviewFindings } from "./CodeReviewFindings";

const meta: Meta<typeof CodeReviewFindings> = { component: CodeReviewFindings };
export default meta;

export const Mixed: StoryObj<typeof CodeReviewFindings> = {
  args: {
    findings: [
      { id: "f1", file: "api.py", line: 10, severity: "high", message: "SQL injection risk" },
      { id: "f2", file: "api.py", line: 22, severity: "low", message: "Naming style" },
      { id: "f3", file: "db.py", line: 5, severity: "medium", message: "Missing index on FK" },
    ],
  },
};
