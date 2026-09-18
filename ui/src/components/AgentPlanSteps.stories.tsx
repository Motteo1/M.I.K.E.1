import type { Meta, StoryObj } from "@storybook/react";
import { AgentPlanSteps } from "./AgentPlanSteps";

const meta: Meta<typeof AgentPlanSteps> = { component: AgentPlanSteps };
export default meta;

export const VacationPlan: StoryObj<typeof AgentPlanSteps> = {
  args: {
    steps: [
      { index: 0, title: "Gather travel docs", status: "completed", min_tier: 0 },
      { index: 1, title: "Book flight", status: "awaiting_approval", min_tier: 2 },
      { index: 2, title: "Reserve hotel", status: "pending", min_tier: 2 },
      { index: 3, title: "Pack bags", status: "pending", min_tier: 0 },
    ],
  },
};
