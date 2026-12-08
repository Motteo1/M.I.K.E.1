import { useEffect, useRef } from "react";
import * as d3 from "d3";
import type { SimulationLinkDatum, SimulationNodeDatum } from "d3";
import type { GraphResponse } from "../types";

interface Props {
  graph: GraphResponse;
}

interface SimNode extends SimulationNodeDatum {
  id: string;
  label: string;
  group: string;
}

type SimLink = SimulationLinkDatum<SimNode>;

export function GraphViz({ graph }: Props) {
  const ref = useRef<SVGSVGElement>(null);

  useEffect(() => {
    if (!ref.current) return;
    const svg = d3.select(ref.current);
    svg.selectAll("*").remove();
    const width = 600;
    const height = 400;

    const nodes: SimNode[] = graph.nodes.map((n) => ({ ...n }));
    const links: SimLink[] = graph.edges.map((e) => ({
      source: e.source,
      target: e.target,
    }));

    const sim = d3
      .forceSimulation<SimNode, SimLink>(nodes)
      .force(
        "link",
        d3
          .forceLink<SimNode, SimLink>(links)
          .id((d) => d.id)
          .distance(90),
      )
      .force("charge", d3.forceManyBody().strength(-200))
      .force("center", d3.forceCenter(width / 2, height / 2))
      .stop();

    // Deterministic layout: run a fixed number of ticks synchronously.
    sim.tick(60);

    svg
      .selectAll<SVGLineElement, SimLink>("line")
      .data(links)
      .join("line")
      .attr("class", "graph-edge")
      .attr("data-testid", (d) => `graph-edge-${(d.source as SimNode).id}-${(d.target as SimNode).id}`)
      .attr("x1", (d) => (d.source as SimNode).x ?? 0)
      .attr("y1", (d) => (d.source as SimNode).y ?? 0)
      .attr("x2", (d) => (d.target as SimNode).x ?? 0)
      .attr("y2", (d) => (d.target as SimNode).y ?? 0);

    svg
      .selectAll<SVGCircleElement, SimNode>("circle")
      .data(nodes)
      .join("circle")
      .attr("class", "graph-node")
      .attr("data-testid", (d) => `graph-node-${d.id}`)
      .attr("cx", (d) => d.x ?? 0)
      .attr("cy", (d) => d.y ?? 0)
      .attr("r", 8);

    svg
      .selectAll<SVGTextElement, SimNode>("text")
      .data(nodes)
      .join("text")
      .attr("class", "graph-label")
      .attr("x", (d) => (d.x ?? 0) + 10)
      .attr("y", (d) => (d.y ?? 0) + 4)
      .text((d) => d.label);
  }, [graph]);

  return (
    <section className="graph-viz" aria-label="Knowledge graph">
      <svg ref={ref} width={600} height={400} viewBox="0 0 600 400" role="img" />
    </section>
  );
}
