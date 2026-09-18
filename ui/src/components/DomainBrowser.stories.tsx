import type { Meta, StoryObj } from "@storybook/react";
import { DomainBrowser } from "./DomainBrowser";
import type { KnowledgeDomain } from "../types";

const meta: Meta<typeof DomainBrowser> = { component: DomainBrowser };
export default meta;

const domains: KnowledgeDomain[] = [
  { id: "d1", name: "Programming", item_count: 12 },
  { id: "d2", name: "Rust", parent_id: "d1", item_count: 5 },
  { id: "d3", name: "TypeScript", parent_id: "d1", item_count: 7 },
  { id: "d4", name: "Cooking", item_count: 3 },
];

export const Tree: StoryObj<typeof DomainBrowser> = {
  args: { domains, selectedId: "d2", onSelect: () => {} },
};
