import { useState } from "react";

export interface NewTaskInput {
  title: string;
  priority: "low" | "medium" | "high";
  due?: string;
}

interface Props {
  onCreate: (task: NewTaskInput) => Promise<boolean> | boolean | void;
  busy?: boolean;
  error?: string | null;
}

export function TaskComposer({ onCreate, busy = false, error }: Props) {
  const [title, setTitle] = useState("");
  const [priority, setPriority] = useState<NewTaskInput["priority"]>("medium");
  const [due, setDue] = useState("");

  const submit = async () => {
    const clean = title.trim();
    if (!clean || busy) return;
    const accepted = await onCreate({ title: clean, priority, due: due || undefined });
    if (accepted === false) return;
    setTitle("");
    setDue("");
    setPriority("medium");
  };

  return (
    <form
      className="task-composer"
      aria-label="Create task"
      onSubmit={(event) => {
        event.preventDefault();
        void submit();
      }}
    >
      <div className="task-composer-row">
        <label className="task-composer-title">
          Task title
          <input
            id="new-task-title"
            value={title}
            onChange={(event) => setTitle(event.target.value)}
            placeholder="What needs doing?"
            maxLength={512}
          />
        </label>
        <label>
          Priority
          <select
            value={priority}
            onChange={(event) => setPriority(event.target.value as NewTaskInput["priority"])}
          >
            <option value="high">High</option>
            <option value="medium">Medium</option>
            <option value="low">Low</option>
          </select>
        </label>
        <label>
          Due date
          <input type="date" value={due} onChange={(event) => setDue(event.target.value)} />
        </label>
        <button type="submit" className="button" disabled={busy || !title.trim()}>
          {busy ? "Adding…" : "Add task"}
        </button>
      </div>
      {error && (
        <p className="form-error" role="alert">
          {error}
        </p>
      )}
    </form>
  );
}
