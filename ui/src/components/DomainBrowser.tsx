import type { KnowledgeDomain } from "../types";

interface Props {
  domains: KnowledgeDomain[];
  selectedId: string | null;
  onSelect: (id: string) => void;
}

export function DomainBrowser({ domains, selectedId, onSelect }: Props) {
  const roots = domains.filter((d) => !d.parent_id);

  const renderNode = (d: KnowledgeDomain, depth: number) => {
    const children = domains.filter((c) => c.parent_id === d.id);
    return (
      <div key={d.id} data-testid={`domain-node-${d.id}`} data-selected={selectedId === d.id}
        className={`domain-node depth-${depth} ${selectedId === d.id ? "selected" : ""}`}>
        <button type="button" onClick={() => onSelect(d.id)}>
          <span className="domain-name">{d.name}</span>
          <span className="domain-count">{d.item_count}</span>
        </button>
        {children.map((c) => renderNode(c, depth + 1))}
      </div>
    );
  };

  return (
    <nav className="domain-browser" aria-label="Knowledge domains">
      {roots.map((r) => renderNode(r, 0))}
    </nav>
  );
}
