import type { Meta, StoryObj } from "@storybook/react";
import { FeedbackSearch } from "./FeedbackSearch";

const meta: Meta<typeof FeedbackSearch> = { component: FeedbackSearch };
export default meta;

export const Default: StoryObj<typeof FeedbackSearch> = {
  args: { onSearch: () => {} },
};
