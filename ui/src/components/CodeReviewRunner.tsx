import { useState } from "react";
import type { CodeReviewFinding, CodeReviewResult } from "../types";
import { CodeReviewFindings } from "./CodeReviewFindings";
import { PanelState } from "./PanelState";

interface Props {
  result: CodeReviewResult | null;
  busy?: boolean;
  error?: string | null;
  onRun: (input: { toolId: string; jobId?: string }) => void;
}

function toFindings(result: CodeReviewResult): CodeReviewFinding[] {
  return result.findings.map((finding, index) => ({
    id: `${finding.file}:${finding.line}:${index}`,
    file: finding.file,
    line: finding.line,
    severity:
      finding.severity === "critical" || finding.severity === "high"
        ? "high"
        : finding.severity === "medium"
          ? "medium"
          : "low",
    message: `${finding.title} — ${finding.recommendation}`,
  }));
}

export function CodeReviewRunner({ result, busy = false, error, onRun }: Props) {
  const [toolId, setToolId] = useState("");
  const [jobId, setJobId] = useState("");
  const [validation, setValidation] = useState<string | null>(null);

  const submit = () => {
    if (!toolId.trim()) {
      setValidation("Enter the registered tool UUID to review.");
      return;
    }
    setValidation(null);
    onRun({ toolId: toolId.trim(), jobId: jobId.trim() || undefined });
  };

  return (
    <div className="runner">
      <form
        className="runner-form"
        aria-label="Run code review"
        onSubmit={(event) => {
          event.preventDefault();
          submit();
        }}
      >
        <label>
          Tool ID
          <input
            value={toolId}
            onChange={(event) => setToolId(event.target.value)}
            placeholder="Registered tool UUID"
            disabled={busy}
          />
        </label>
        <label>
          Builder job ID <span className="optional">(optional)</span>
          <input
            value={jobId}
            onChange={(event) => setJobId(event.target.value)}
            placeholder="Job UUID"
            disabled={busy}
          />
        </label>
        <button type="submit" className="button" disabled={busy}>
          {busy ? "Reviewing…" : "Run review"}
        </button>
      </form>

      {validation && (
        <p className="form-error" role="alert">
          {validation}
        </p>
      )}
      {error && (
        <p className="form-error" role="alert">
          {error}
        </p>
      )}

      {result ? (
        <section className="review-result" aria-label="Code review result">
          <div className="review-summary">
            <span className="review-score" data-testid="review-score">
              {result.overall_score}
            </span>
            <div>
              <h4>Review score</h4>
              <p>
                {result.reviewer} · {result.commit_hash.slice(0, 12)}
              </p>
            </div>
          </div>
          <p className="panel-hint">{result.summary}</p>
          <CodeReviewFindings findings={toFindings(result)} />
          {result.findings.length === 0 && (
            <PanelState status="empty" title="No findings" message="This review returned no issues." />
          )}
        </section>
      ) : (
        <p className="panel-hint">Run a review to see its score and findings.</p>
      )}
    </div>
  );
}
