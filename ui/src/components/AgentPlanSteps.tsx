import type { AgentPlanStep } from "../types";

interface Props {
  steps: AgentPlanStep[];
}

export function AgentPlanSteps({ steps }: Props) {
  const ordered = [...steps].sort((a, b) => a.index - b.index);
  return (
    <ol className="agent-plan" aria-label="Agent plan steps">
      {ordered.map((s) => (
        <li
          key={s.index}
          data-testid={`plan-step-${s.index}`}
          className={`plan-step status-${s.status} ${s.min_tier >= 2 ? "checkpoint" : ""}`}
        >
          <span className="step-title">{s.title}</span>
          <span className="step-status">{s.status.replace(/_/g, " ")}</span>
          {s.min_tier >= 2 && <span className="step-tier">checkpoint · tier {s.min_tier}</span>}
        </li>
      ))}
    </ol>
  );
}
