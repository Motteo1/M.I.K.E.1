import { useMemo, useState } from "react";
import type { ApprovalRequest } from "../types";

interface Props {
  requests: ApprovalRequest[];
  onApprove: (id: string) => void;
  onReject: (id: string) => void;
  onApproveBatch?: (batchId: string, items: ApprovalRequest[]) => void;
  onRejectBatch?: (batchId: string, items: ApprovalRequest[]) => void;
}

type SortKey = "newest" | "risk" | "urgency";

const TIER_LABEL: Record<number, string> = {
  0: "Tier 0 · Auto",
  1: "Tier 1 · Quick",
  2: "Tier 2 · Standard",
  3: "Tier 3 · Escalated",
};

function DimensionBar({
  name,
  value,
}: {
  name: keyof ApprovalRequest["dimensions"];
  value: number;
}) {
  const pct = Math.round(Math.max(0, Math.min(1, value)) * 100);
  return (
    <div className="dim-row">
      <span className="dim-name">{name}</span>
      <div
        className="dim-track"
        role="presentation"
      >
        <div
          className="dim-fill"
          data-testid={`dim-bar-${name}`}
          data-width={pct}
          style={{ width: `${pct}%` }}
        />
      </div>
      <span className="dim-value">{pct}%</span>
    </div>
  );
}

function ApprovalCard({
  req,
  onApprove,
  onReject,
}: {
  req: ApprovalRequest;
  onApprove: (id: string) => void;
  onReject: (id: string) => void;
}) {
  return (
    <article className={`approval-card tier-${req.tier}`} data-testid={`approval-card-${req.id}`}>
      <header>
        <span className={`tier-badge tier-badge-${req.tier}`}>{TIER_LABEL[req.tier]}</span>
        <span className="action-type">{req.action_type}</span>
      </header>
      <p className="summary">{req.summary}</p>
      <div className="dimensions">
        <DimensionBar name="risk" value={req.dimensions.risk} />
        <DimensionBar name="urgency" value={req.dimensions.urgency} />
        <DimensionBar name="scope" value={req.dimensions.scope} />
      </div>
      <footer>
        <button type="button" onClick={() => onApprove(req.id)}>Approve</button>
        <button type="button" onClick={() => onReject(req.id)}>Reject</button>
      </footer>
    </article>
  );
}

function groupByBatch(
  requests: ApprovalRequest[],
): { batchId: string | null; items: ApprovalRequest[] }[] {
  const batches = new Map<string, ApprovalRequest[]>();
  const solo: ApprovalRequest[] = [];
  for (const r of requests) {
    if (r.batch_id) {
      const list = batches.get(r.batch_id) ?? [];
      list.push(r);
      batches.set(r.batch_id, list);
    } else {
      solo.push(r);
    }
  }
  const grouped = [...batches.entries()].map(([batchId, items]) => ({
    batchId,
    items,
  }));
  return [...grouped, { batchId: null, items: solo }];
}

export function ApprovalDashboard({
  requests,
  onApprove,
  onReject,
  onApproveBatch,
  onRejectBatch,
}: Props) {
  const [tier, setTier] = useState<string>("all");
  const [type, setType] = useState<string>("all");
  const [sort, setSort] = useState<SortKey>("newest");

  const types = useMemo(
    () => [...new Set(requests.map((request) => request.action_type))].sort(),
    [requests],
  );

  const visible = useMemo(() => {
    const filtered = requests.filter(
      (request) =>
        (tier === "all" || String(request.tier) === tier) &&
        (type === "all" || request.action_type === type),
    );
    return [...filtered].sort((a, b) => {
      if (sort === "newest") return Date.parse(b.created_at) - Date.parse(a.created_at);
      return b.dimensions[sort] - a.dimensions[sort];
    });
  }, [requests, tier, type, sort]);

  return (
    <section className="approval-dashboard" aria-label="Approval dashboard">
      <div className="approval-filters">
        <label>
          Tier
          <select aria-label="Filter by tier" value={tier} onChange={(event) => setTier(event.target.value)}>
            <option value="all">All tiers</option>
            <option value="1">Tier 1</option>
            <option value="2">Tier 2</option>
            <option value="3">Tier 3</option>
          </select>
        </label>
        <label>
          Action
          <select aria-label="Filter by action" value={type} onChange={(event) => setType(event.target.value)}>
            <option value="all">All actions</option>
            {types.map((entry) => (
              <option key={entry} value={entry}>
                {entry}
              </option>
            ))}
          </select>
        </label>
        <label>
          Sort
          <select
            aria-label="Sort approvals"
            value={sort}
            onChange={(event) => setSort(event.target.value as SortKey)}
          >
            <option value="newest">Newest first</option>
            <option value="risk">Highest risk</option>
            <option value="urgency">Most urgent</option>
          </select>
        </label>
        <span className="approval-count" data-testid="approval-count">
          Showing {visible.length} of {requests.length}
        </span>
      </div>

      {visible.length === 0 ? (
        <p className="panel-hint">No requests match these filters.</p>
      ) : (
        groupByBatch(visible).map(({ batchId, items }) =>
          batchId ? (
            <div key={batchId} className="batch" data-testid={`batch-${batchId}`}>
              <h3>Batch ({items.length} requests)</h3>
              {(onApproveBatch || onRejectBatch) && (
                <div className="batch-actions">
                  {onRejectBatch && (
                    <button type="button" onClick={() => onRejectBatch(batchId, items)}>
                      Reject all
                    </button>
                  )}
                  {onApproveBatch && (
                    <button type="button" onClick={() => onApproveBatch(batchId, items)}>
                      Approve all
                    </button>
                  )}
                </div>
              )}
              {items.map((r) => (
                <ApprovalCard key={r.id} req={r} onApprove={onApprove} onReject={onReject} />
              ))}
            </div>
          ) : (
            items.map((r) => (
              <ApprovalCard key={r.id} req={r} onApprove={onApprove} onReject={onReject} />
            ))
          ),
        )
      )}
    </section>
  );
}
