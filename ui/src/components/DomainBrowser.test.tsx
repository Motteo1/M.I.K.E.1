import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { DomainBrowser } from "./DomainBrowser";
import type { KnowledgeDomain } from "../types";

const domains: KnowledgeDomain[] = [
  { id: "d1", name: "Programming", item_count: 12 },
  { id: "d2", name: "Rust", parent_id: "d1", item_count: 5 },
  { id: "d3", name: "Cooking", item_count: 3 },
];

describe("DomainBrowser", () => {
  it("renders top-level domains as tree roots", () => {
    render(<DomainBrowser domains={domains} selectedId={null} onSelect={() => {}} />);
    expect(screen.getByText("Programming")).toBeInTheDocument();
    expect(screen.getByText("Cooking")).toBeInTheDocument();
  });

  it("nests children under their parent", () => {
    render(<DomainBrowser domains={domains} selectedId={null} onSelect={() => {}} />);
    const root = screen.getByTestId("domain-node-d1");
    expect(root.textContent).toContain("Rust");
  });

  it("shows item counts", () => {
    render(<DomainBrowser domains={domains} selectedId={null} onSelect={() => {}} />);
    expect(screen.getByText(/12/)).toBeInTheDocument();
  });

  it("marks the selected domain and emits selection", async () => {
    const onSelect = vi.fn();
    render(<DomainBrowser domains={domains} selectedId="d3" onSelect={onSelect} />);
    const node = screen.getByTestId("domain-node-d3");
    expect(node.getAttribute("data-selected")).toBe("true");
    await userEvent.click(screen.getByText("Programming"));
    expect(onSelect).toHaveBeenCalledWith("d1");
  });
});
