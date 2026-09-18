import type { Task } from "../types";

interface Props {
  tasks: Task[];
  onToggle: (id: string) => void;
}

export function TaskList({ tasks, onToggle }: Props) {
  return (
    <section className="task-list" aria-label="Tasks">
      <ul role="list">
        {tasks.map((t) => (
          <li
            key={t.id}
            data-testid={`task-${t.id}`}
            className={`task priority-${t.priority} ${t.done ? "done" : ""}`}
          >
            <label>
              <input
                type="checkbox"
                checked={t.done}
                onChange={() => onToggle(t.id)}
              />
              <span>{t.title}</span>
            </label>
          </li>
        ))}
      </ul>
    </section>
  );
}
