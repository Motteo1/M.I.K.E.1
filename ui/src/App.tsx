import { useCallback, useEffect, useState } from "react";
import { UNAUTHORIZED_EVENT, apiFetch, isAuthenticated, logout } from "./api";
import { ApprovalDashboard } from "./components/ApprovalDashboard";
import { Chat } from "./components/Chat";
import { DomainBrowser } from "./components/DomainBrowser";
import { CalendarPanel } from "./components/CalendarPanel";
import { LoginScreen } from "./components/LoginScreen";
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

interface ApiChatReply {
  reply: string;
  conversation_id: string;
  message_id?: string | null;
}

const PRIORITY_WORDS = ["high", "high", "medium", "low", "low"] as const;

export function App() {
  const [authed, setAuthed] = useState(isAuthenticated);
  const [messages, setMessages] = useState<ChatMessage[]>([]);
  const [requests] = useState<ApprovalRequest[]>([]);
  const [domains] = useState<KnowledgeDomain[]>([]);
  const [events, setEvents] = useState<CalendarEvent[]>([]);
  const [tasks, setTasks] = useState<Task[]>([]);
  const [selectedDomain, setSelectedDomain] = useState<string | null>(null);

  useEffect(() => {
    // The API client dispatches this when a refresh fails; drop straight back
    // to the sign-in screen instead of showing stale, unauthorized data.
    const onUnauthorized = () => setAuthed(false);
    window.addEventListener(UNAUTHORIZED_EVENT, onUnauthorized);
    return () => window.removeEventListener(UNAUTHORIZED_EVENT, onUnauthorized);
  }, []);

  const refreshTasks = useCallback(async () => {
    try {
      const data = await apiFetch<{ items: ApiTask[] }>("/v1/tasks");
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
    if (!authed) return;
    void refreshTasks();
    void apiFetch<{ items: Array<CalendarEvent & { kind: string }> }>("/v1/schedule/timeline")
      .then((data) => {
        setEvents(data.items.filter((i) => i.kind === "event"));
      })
      .catch(() => {
        // offline tolerance: keep the last known events (P5-T02 semantics)
      });
  }, [authed, refreshTasks]);

  const completeTask = useCallback(
    async (id: string) => {
      try {
        await apiFetch(`/v1/tasks/${id}/complete`, { method: "POST" });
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
      const reply = await apiFetch<ApiChatReply>("/v1/chat", {
        method: "POST",
        body: JSON.stringify({ message: content }),
      });
      setMessages((prev) => [
        ...prev,
        {
          id: reply.message_id ?? `assistant-${Date.now()}`,
          role: "assistant",
          content: reply.reply,
          created_at: new Date().toISOString(),
        },
      ]);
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

  const signOut = useCallback(() => {
    logout();
    setAuthed(false);
  }, []);

  if (!authed) {
    return <LoginScreen onAuthenticated={() => setAuthed(true)} />;
  }

  return (
    <main className="app">
      <header className="app-header">
        <h1>Mike</h1>
        <div className="app-header-actions">
          <ReminderBell />
          <button type="button" className="link-button" onClick={signOut}>
            Sign out
          </button>
        </div>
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
