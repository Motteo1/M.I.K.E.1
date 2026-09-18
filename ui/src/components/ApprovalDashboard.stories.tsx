import type { Meta, StoryObj } from "@storybook/react";
import { ApprovalDashboard } from "./ApprovalDashboard";
import type { ApprovalRequest } from "../types";

const meta: Meta<typeof ApprovalDashboard> = {
  component: ApprovalDashboard,
};
export default meta;

const requests: ApprovalRequest[] = [
  {
    id: "a1",
    action_type: "deploy_tool",
    tier: 2,
    status: "pending",
    summary: "Deploy blog tool to production",
    dimensions: { risk: 0.8, urgency: 0.4, scope: 0.6 },
    created_at: "2026-09-18T00:00:00Z",
  },
  {
    id: "a2",
    action_type: "system_patch",
    tier: 3,
    status: "pending",
    summary: "Apply security patch to auth service",
    dimensions: { risk: 0.95, urgency: 0.9, scope: 0.5 },
    created_at: "2026-09-18T00:01:00Z",
  },
  {
    id: "b1",
    action_type: "task_create",
    tier: 1,
    status: "pending",
    summary: "Create task: water plants",
    batch_id: "batch-7",
    dimensions: { risk: 0.2, urgency: 0.5, scope: 0.1 },
    created_at: "2026-09-18T00:02:00Z",
  },
  {
    id: "b2",
    action_type: "task_create",
    tier: 1,
    status: "pending",
    summary: "Create task: order groceries",
    batch_id: "batch-7",
    dimensions: { risk: 0.2, urgency: 0.4, scope: 0.1 },
    created_at: "2026-09-18T00:02:10Z",
  },
];

export const MixedTiers: StoryObj<typeof ApprovalDashboard> = {
  args: { requests, onApprove: () => {}, onReject: () => {} },
};
