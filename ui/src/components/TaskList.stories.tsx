import type { Meta, StoryObj } from "@storybook/react";
import { TaskList } from "./TaskList";

const meta: Meta<typeof TaskList> = { component: TaskList };
export default meta;

export const Mixed: StoryObj<typeof TaskList> = {
  args: {
    tasks: [
      { id: "t1", title: "Ship release", priority: "high", done: false },
      { id: "t2", title: "Review PRs", priority: "medium", done: false },
      { id: "t3", title: "Read paper", priority: "low", done: true },
    ],
    onToggle: () => {},
  },
};
