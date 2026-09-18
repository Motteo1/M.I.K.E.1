import type { Meta, StoryObj } from "@storybook/react";
import { GraphViz } from "./GraphViz";

const meta: Meta<typeof GraphViz> = { component: GraphViz };
export default meta;

export const SmallGraph: StoryObj<typeof GraphViz> = {
  args: {
    graph: {
      nodes: [
        { id: "n1", label: "Rust", group: "lang" },
        { id: "n2", label: "Cargo", group: "tool" },
        { id: "n3", label: "TypeScript", group: "lang" },
        { id: "n4", label: "Vite", group: "tool" },
      ],
      edges: [
        { source: "n1", target: "n2", weight: 1 },
        { source: "n3", target: "n4", weight: 1 },
        { source: "n1", target: "n3", weight: 0.4 },
      ],
    },
  },
};
