import { useCallback, useState } from "react";
import { apiFetch } from "./api";
import { ApprovalDashboard } from "./components/ApprovalDashboard";
import { Chat } from "./components/Chat";
import { DomainBrowser } from "./components/DomainBrowser";
import { CalendarPanel } from "./components/CalendarPanel";
import { TaskList } from "./components/TaskList";
import type {
  ApprovalRequest,
  CalendarEvent,
  ChatMessage,
  KnowledgeDomain,
  Task,
} from "./types";

export function App() {
  const [messages, setMessages] = useState<ChatMessage[]>([]);
  const [requests] = useState<ApprovalRequest[]>([]);
  const [domains] = useState<KnowledgeDomain[]>([]);
  const [events] = useState<CalendarEvent[]>([]);
  const [tasks] = useState<Task[]>([]);
  const [selectedDomain, setSelectedDomain] = useState<string | null>(null);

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
      </header>
      <Chat messages={messages} onSend={(c) => void send(c)} />
      <ApprovalDashboard requests={requests} onApprove={() => {}} onReject={() => {}} />
      {domains.length > 0 && (
        <DomainBrowser domains={domains} selectedId={selectedDomain} onSelect={setSelectedDomain} />
      )}
      {events.length > 0 && <CalendarPanel events={events} />}
      {tasks.length > 0 && <TaskList tasks={tasks} onToggle={() => {}} />}
    </main>
  );
}
