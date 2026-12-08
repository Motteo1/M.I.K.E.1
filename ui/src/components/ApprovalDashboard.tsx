import type { ApprovalRequest } from "../types";

interface Props {
  requests: ApprovalRequest[];
  onApprove: (id: string) => void;
  onReject: (id: string) => void;
  onApproveBatch?: (batchId: string, items: ApprovalRequest[]) => void;
  onRejectBatch?: (batchId: string, items: ApprovalRequest[]) => void;
}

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
  return (
    <section className="approval-dashboard" aria-label="Approval dashboard">
      {groupByBatch(requests).map(({ batchId, items }) =>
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
      )}
    </section>
  );
}
