import type { Meta, StoryObj } from "@storybook/react";
import { PlannerPanel } from "./PlannerPanel";

const meta: Meta<typeof PlannerPanel> = { component: PlannerPanel };
export default meta;

export const Empty: StoryObj<typeof PlannerPanel> = {
  args: { plan: null, onCreate: () => {} },
};

export const WithPlan: StoryObj<typeof PlannerPanel> = {
  args: {
    onCreate: () => {},
    plan: {
      plan_id: "p1",
      title: "Kyoto trip",
      status: "ready",
      overall_progress: 0,
      created_at: "2026-09-18T00:00:00Z",
      steps: [
        { index: 0, title: "Research neighborhoods", status: "pending", min_approval_tier: 0 },
        { index: 1, title: "Book the hotel", status: "awaiting_approval", min_approval_tier: 2 },
        { index: 2, title: "Build a daily itinerary", status: "pending", min_approval_tier: 0 },
      ],
    },
  },
};
