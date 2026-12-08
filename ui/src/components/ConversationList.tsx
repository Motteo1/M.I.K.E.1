import type { ConversationSummary } from "../types";
import { PanelState } from "./PanelState";

interface Props {
  conversations: ConversationSummary[];
  activeId: string | null;
  status?: "loading" | "ready" | "error";
  error?: string | null;
  onSelect: (id: string) => void;
  onNew: () => void;
  onRefresh: () => void;
}

function timeLabel(iso: string | null | undefined): string {
  if (!iso) return "";
  return new Date(iso).toLocaleDateString([], { month: "short", day: "numeric" });
}

export function ConversationList({
  conversations,
  activeId,
  status = "ready",
  error,
  onSelect,
  onNew,
  onRefresh,
}: Props) {
  return (
    <section className="conversation-list" aria-label="Conversations">
      <div className="conversation-heading">
        <h3>Conversations</h3>
        <button type="button" className="button button-secondary" onClick={onNew}>
          New conversation
        </button>
      </div>

      {status === "loading" && conversations.length === 0 ? (
        <PanelState status="loading" title="Loading conversations…" />
      ) : status === "error" ? (
        <PanelState
          status="error"
          title="Could not load conversations"
          message={error ?? undefined}
          onRetry={onRefresh}
        />
      ) : conversations.length === 0 ? (
        <PanelState
          status="empty"
          title="No conversations yet"
          message="Send a message to start your first conversation with Mike."
        />
      ) : (
        <ul className="conversation-items">
          {conversations.map((conversation) => (
            <li key={conversation.id}>
              <button
                type="button"
                className="conversation-item"
                aria-current={activeId === conversation.id ? "true" : undefined}
                onClick={() => onSelect(conversation.id)}
              >
                <span className="conversation-title">
                  {conversation.title?.trim() || "Untitled conversation"}
                </span>
                <span className="conversation-meta">
                  {conversation.message_count} message{conversation.message_count === 1 ? "" : "s"}
                  {conversation.last_message_at ? ` · ${timeLabel(conversation.last_message_at)}` : ""}
                </span>
              </button>
            </li>
          ))}
        </ul>
      )}

      <button type="button" className="link-button conversation-refresh" onClick={onRefresh}>
        Refresh conversations
      </button>
    </section>
  );
}
