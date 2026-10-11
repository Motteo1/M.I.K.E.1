import { useCallback, useEffect, useState } from "react";
import { apiFetch } from "./api";
import { ApprovalDashboard } from "./components/ApprovalDashboard";
import { Chat } from "./components/Chat";
import { DomainBrowser } from "./components/DomainBrowser";
import { CalendarPanel } from "./components/CalendarPanel";
import { ReminderBell } from "./components/ReminderBell";
import { SchedulePanel } from "./components/SchedulePanel";
import { TaskList } from "./components/TaskList";
import type {
  ApprovalRequest,
  CalendarEvent,
  ChatMessage,
  KnowledgeDomain,
  Task,
} from "./types";

interface ApiTask {
  id: string;
  title: string;
  status: string;
  priority: number;
  due_date: string | null;
}

const PRIORITY_WORDS = ["high", "high", "medium", "low", "low"] as const;

export function App() {
  const [messages, setMessages] = useState<ChatMessage[]>([]);
  const [requests] = useState<ApprovalRequest[]>([]);
  const [domains] = useState<KnowledgeDomain[]>([]);
  const [events, setEvents] = useState<CalendarEvent[]>([]);
  const [tasks, setTasks] = useState<Task[]>([]);
  const [selectedDomain, setSelectedDomain] = useState<string | null>(null);

  const refreshTasks = useCallback(async () => {
    try {
      const data = await apiFetch<{ items: ApiTask[] }>("/api/v1/tasks");
      setTasks(
        data.items.map((t) => ({
          id: t.id,
          title: t.title,
          priority: PRIORITY_WORDS[t.priority] ?? "medium",
          due: t.due_date ?? undefined,
          done: t.status === "done",
        })),
      );
    } catch {
      // offline: keep the last known tasks (P5-T02 semantics)
    }
  }, []);

  useEffect(() => {
    void refreshTasks();
    void apiFetch<{ items: Array<CalendarEvent & { kind: string }> }>("/api/v1/schedule/timeline")
      .then((data) => {
        setEvents(data.items.filter((i) => i.kind === "event"));
      })
      .catch(() => {
        // offline tolerance: keep the last known events (P5-T02 semantics)
      });
  }, []);

  const completeTask = useCallback(
    async (id: string) => {
      try {
        await apiFetch(`/api/v1/tasks/${id}/complete`, { method: "POST" });
      } catch {
        // 409 (already done) or offline — the refresh reconciles state.
      }
      await refreshTasks();
    },
    [refreshTasks],
  );

  const send = useCallback(async (content: string) => {
    const optimistic: ChatMessage = {
      id: `local-${Date.now()}`,
      role: "user",
      content,
      created_at: new Date().toISOString(),
    };
    setMessages((prev) => [...prev, optimistic]);
    try {
      const reply = await apiFetch<ChatMessage>("/chat/messages", {
        method: "POST",
        body: JSON.stringify({ content }),
      });
      setMessages((prev) => [...prev, reply]);
    } catch {
      const error: ChatMessage = {
        id: `err-${Date.now()}`,
        role: "assistant",
        content: "(offline — message queued)",
        created_at: new Date().toISOString(),
      };
      setMessages((prev) => [...prev, error]);
    }
  }, []);

  return (
    <main className="app">
      <header className="app-header">
        <h1>Mike</h1>
        <ReminderBell />
      </header>
      <Chat messages={messages} onSend={(c) => void send(c)} />
      <ApprovalDashboard requests={requests} onApprove={() => {}} onReject={() => {}} />
      {domains.length > 0 && (
        <DomainBrowser domains={domains} selectedId={selectedDomain} onSelect={setSelectedDomain} />
      )}
      <CalendarPanel events={events} />
      <SchedulePanel />
      {tasks.length > 0 && (
        <TaskList tasks={tasks} onToggle={(id) => void completeTask(id)} />
      )}
    </main>
  );
}
