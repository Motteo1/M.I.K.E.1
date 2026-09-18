import { render, screen } from "@testing-library/react";
import { GraphViz } from "./GraphViz";
import type { GraphResponse } from "../types";

describe("GraphViz", () => {
  it("renders nodes and edges from the graph response", () => {
    const graph: GraphResponse = {
      nodes: [
        { id: "n1", label: "Rust", group: "lang" },
        { id: "n2", label: "Cargo", group: "tool" },
      ],
      edges: [{ source: "n1", target: "n2", weight: 1 }],
    };
    render(<GraphViz graph={graph} />);
    expect(screen.getAllByTestId(/^graph-node-/)).toHaveLength(2);
    expect(screen.getAllByTestId(/^graph-edge-/)).toHaveLength(1);
  });
});
