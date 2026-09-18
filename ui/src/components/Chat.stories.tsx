import type { Meta, StoryObj } from "@storybook/react";
import { Chat } from "./Chat";
import type { ChatMessage } from "../types";

const meta: Meta<typeof Chat> = { component: Chat };
export default meta;

const messages: ChatMessage[] = [
  { id: "m1", role: "user", content: "Summarize today's news", created_at: "2026-09-18T09:00:00Z" },
  { id: "m2", role: "assistant", content: "Here are the 3 key stories today…", created_at: "2026-09-18T09:00:04Z" },
];

export const WithHistory: StoryObj<typeof Chat> = {
  args: { messages, onSend: () => {} },
};

export const Empty: StoryObj<typeof Chat> = {
  args: { messages: [], onSend: () => {} },
};
