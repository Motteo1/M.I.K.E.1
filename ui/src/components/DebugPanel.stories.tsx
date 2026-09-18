import type { Meta, StoryObj } from "@storybook/react";
import { DebugPanel } from "./DebugPanel";

const meta: Meta<typeof DebugPanel> = { component: DebugPanel };
export default meta;

export const Tier3Access: StoryObj<typeof DebugPanel> = {
  args: {
    userTier: 3,
    traces: [
      { id: "t1", service: "api-gateway", level: "error", event: "upstream timeout", timestamp: "2026-09-18T00:00:00Z" },
      { id: "t2", service: "kb-service", level: "info", event: "retrieve ok", timestamp: "2026-09-18T00:00:01Z" },
    ],
  },
};

export const Tier2Denied: StoryObj<typeof DebugPanel> = {
  args: { userTier: 2, traces: [] },
};
