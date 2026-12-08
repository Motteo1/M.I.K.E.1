import { useState } from "react";
import type { ChatMessage } from "../types";

interface Props {
  messages: ChatMessage[];
  onSend: (content: string) => void;
  busy?: boolean;
}

export function Chat({ messages, onSend, busy = false }: Props) {
  const [draft, setDraft] = useState("");

  const submit = () => {
    const content = draft.trim();
    if (!content) return;
    onSend(content);
    setDraft("");
  };

  return (
    <section className="chat" aria-label="Chat">
      <div className="chat-history">
        {messages.map((m) => (
          <div key={m.id} className={`chat-msg ${m.role}`} data-testid={`msg-${m.id}`}>
            <span className="msg-content">{m.content}</span>
          </div>
        ))}
      </div>
      <form
        className="chat-composer"
        onSubmit={(e) => {
          e.preventDefault();
          submit();
        }}
      >
        <input
          value={draft}
          onChange={(e) => setDraft(e.target.value)}
          placeholder="Ask Mike anything…"
          aria-label="Message"
        />
        <button type="submit" disabled={busy}>
          {busy ? "Sending…" : "Send"}
        </button>
      </form>
    </section>
  );
}
