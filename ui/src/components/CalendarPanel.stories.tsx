import type { Meta, StoryObj } from "@storybook/react";
import { CalendarPanel } from "./CalendarPanel";

const meta: Meta<typeof CalendarPanel> = { component: CalendarPanel };
export default meta;

export const Day: StoryObj<typeof CalendarPanel> = {
  args: {
    events: [
      { id: "e1", title: "Standup", start: "2026-09-18T09:00:00Z", end: "2026-09-18T09:15:00Z" },
      { id: "e2", title: "Design review", start: "2026-09-18T14:00:00Z", end: "2026-09-18T15:00:00Z" },
    ],
  },
};
