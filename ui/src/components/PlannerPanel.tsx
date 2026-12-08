import { useState } from "react";
import type { AgentPlanResult, AgentPlanStep } from "../types";
import { AgentPlanSteps } from "./AgentPlanSteps";

interface Props {
  plan: AgentPlanResult | null;
  busy?: boolean;
  error?: string | null;
  onCreate: (goal: string) => void;
}

export function PlannerPanel({ plan, busy = false, error, onCreate }: Props) {
  const [goal, setGoal] = useState("");
  const [validation, setValidation] = useState<string | null>(null);

  const submit = () => {
    const clean = goal.trim();
    if (!clean) {
      setValidation("Describe the goal you want Mike to plan.");
      return;
    }
    setValidation(null);
    onCreate(clean);
  };

  const steps = plan?.steps.map((step) => ({
    index: step.index,
    title: step.title,
    status: step.status as AgentPlanStep["status"],
    min_tier: (step.min_approval_tier ?? 0) as 0 | 1 | 2 | 3,
  })) ?? [];

  return (
    <div className="runner">
      <form
        className="runner-form"
        aria-label="Create agent plan"
        onSubmit={(event) => {
          event.preventDefault();
          submit();
        }}
      >
        <label className="runner-wide">
          Goal
          <textarea
            value={goal}
            onChange={(event) => setGoal(event.target.value)}
            placeholder="e.g. Plan a three-day trip to Kyoto"
            rows={3}
            disabled={busy}
          />
        </label>
        <button type="submit" className="button" disabled={busy}>
          {busy ? "Planning…" : "Create plan"}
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

      {plan ? (
        <section className="plan-result" aria-label="Agent plan result">
          <div className="review-summary">
            <span className="review-score">{plan.overall_progress}%</span>
            <div>
              <h4>{plan.title}</h4>
              <p>
                {plan.status} · {steps.length} steps
              </p>
            </div>
          </div>
          <AgentPlanSteps steps={steps} />
        </section>
      ) : (
        <p className="panel-hint">Create a plan to see its ordered, checkpointed steps.</p>
      )}
    </div>
  );
}
