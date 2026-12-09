import { useEffect, useRef, useState } from "react";
import type { ChatMessage } from "../types";

interface Props {
  messages: ChatMessage[];
  onSend: (content: string) => Promise<boolean> | boolean | void;
  busy?: boolean;
  suggestions?: string[];
}

const DEFAULT_SUGGESTIONS = [
  "What is on my plate today?",
  "Summarise my open tasks",
  "Draft a short reply to my last email",
];

export function Chat({ messages, onSend, busy = false, suggestions = DEFAULT_SUGGESTIONS }: Props) {
  const [draft, setDraft] = useState("");
  const historyRef = useRef<HTMLDivElement | null>(null);

  // Keep the newest message in view as the conversation grows.
  useEffect(() => {
    const node = historyRef.current;
    if (node) node.scrollTop = node.scrollHeight;
  }, [messages.length, busy]);

  const sendText = async (content: string) => {
    const clean = content.trim();
    if (!clean || busy) return;
    const accepted = await onSend(clean);
    // A failed send keeps the text so the user can try again.
    if (accepted !== false) setDraft("");
  };

  return (
    <section className="chat" aria-label="Chat">
      <div className="chat-history" ref={historyRef} aria-live="polite">
        {messages.length === 0 && (
          <div className="chat-starters" data-testid="chat-starters">
            <p className="panel-hint">Start with one of these:</p>
            {suggestions.map((suggestion) => (
              <button
                key={suggestion}
                type="button"
                className="button button-secondary"
                disabled={busy}
                onClick={() => void sendText(suggestion)}
              >
                {suggestion}
              </button>
            ))}
          </div>
        )}
        {messages.map((m) => (
          <div key={m.id} className={`chat-msg ${m.role}`} data-testid={`msg-${m.id}`}>
            <span className="msg-content">{m.content}</span>
          </div>
        ))}
        {busy && (
          <div className="chat-msg assistant chat-typing" data-testid="chat-typing">
            Mike is typing…
          </div>
        )}
      </div>
      <form
        className="chat-composer"
        onSubmit={(e) => {
          e.preventDefault();
          void sendText(draft);
        }}
      >
        <textarea
          value={draft}
          onChange={(e) => setDraft(e.target.value)}
          onKeyDown={(event) => {
            if (event.key === "Enter" && !event.shiftKey) {
              event.preventDefault();
              void sendText(draft);
            }
          }}
          rows={2}
          placeholder="Ask Mike anything… Enter to send, Shift+Enter for a new line"
          aria-label="Message"
        />
        <button type="submit" disabled={busy}>
          {busy ? "Sending…" : "Send"}
        </button>
      </form>
    </section>
  );
}
