import type { CodeReviewFinding } from "../types";

interface Props {
  findings: CodeReviewFinding[];
}

const SEVERITIES = ["high", "medium", "low"] as const;

export function CodeReviewFindings({ findings }: Props) {
  return (
    <section className="code-review" aria-label="Code review findings">
      {SEVERITIES.map((sev) => {
        const group = findings.filter((f) => f.severity === sev);
        if (group.length === 0) return null;
        return (
          <div key={sev} data-testid={`severity-${sev}`} className={`severity-group sev-${sev}`}>
            <h4>{sev.toUpperCase()} ({group.length})</h4>
            <ul role="list">
              {group.map((f) => (
                <li key={f.id}>
                  <span className="finding-loc">{f.file}:{f.line}</span>
                  <span className="finding-msg">{f.message}</span>
                </li>
              ))}
            </ul>
          </div>
        );
      })}
    </section>
  );
}
