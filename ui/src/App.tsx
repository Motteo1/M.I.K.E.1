import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { UNAUTHORIZED_EVENT, apiFetch, isAuthenticated, logout } from "./api";
import { AnalyticsCharts } from "./components/AnalyticsCharts";
import { ApprovalDashboard } from "./components/ApprovalDashboard";
import {
  ApprovalDecisionDialog,
  type DecisionFactors,
} from "./components/ApprovalDecisionDialog";
import { CalendarPanel } from "./components/CalendarPanel";
import { Chat } from "./components/Chat";
import { CodeReviewRunner } from "./components/CodeReviewRunner";
import { ConversationList } from "./components/ConversationList";
import { DiagnosticRuns } from "./components/DiagnosticRuns";
import { DebugPanel } from "./components/DebugPanel";
import { DomainBrowser } from "./components/DomainBrowser";
import { FeedbackSearch } from "./components/FeedbackSearch";
import { GraphViz } from "./components/GraphViz";
import { LoginScreen } from "./components/LoginScreen";
import { PanelState } from "./components/PanelState";
import { PlannerPanel } from "./components/PlannerPanel";
import { ReminderBell } from "./components/ReminderBell";
import { SchedulePanel } from "./components/SchedulePanel";
import { SettingsPanel } from "./components/SettingsPanel";
import { ShortcutHelp } from "./components/ShortcutHelp";
import { Tabs } from "./components/Tabs";
import { Toasts } from "./components/Toasts";
import { TaskComposer, type NewTaskInput } from "./components/TaskComposer";
import { TaskList } from "./components/TaskList";
import { TelegramLink } from "./components/TelegramLink";
import { ThemeToggle } from "./components/ThemeToggle";
import { TodayPanel } from "./components/TodayPanel";
import { UploadWidget } from "./components/UploadWidget";
import { useApiData } from "./hooks/useApiData";
import { useOnlineStatus } from "./hooks/useOnlineStatus";
import { useToasts } from "./hooks/useToasts";
import {
  applyTheme,
  readThemeMode,
  storeThemeMode,
  type ThemeMode,
} from "./theme";
import type {
  AgentPlanResult,
  ApprovalRequest,
  AnalyticsResponse,
  CalendarEvent,
  ChatMessage,
  CodeReviewResult,
  ConversationDetail,
  ConversationMessage,
  ConversationSummary,
  DiagnosticRun,
  GraphResponse,
  Interest,
  Task,
  WeatherSettings,
} from "./types";

interface ApiTask {
  id: string;
  title: string;
  status: string;
  priority: number;
  due_date: string | null;
}

interface ApiApproval {
  id: string;
  action_type: string;
  tier: number;
  status: string;
  summary: string;
  batch_id?: string | null;
  risk_score: number;
  urgency_score: number;
  scope_score: number;
  created_at?: string | null;
}

interface ApiChatReply {
  reply: string;
  conversation_id: string;
  message_id?: string | null;
}

interface DecisionState {
  request: ApprovalRequest;
  action: "approve" | "reject";
  batchId?: string;
}

type ChatStatus = "idle" | "loading" | "ready" | "error";

interface ApiScheduleItem extends CalendarEvent {
  kind: string;
}

const PRIORITY_WORDS = ["high", "high", "medium", "low", "low"] as const;
const PRIORITY_NUMBERS: Record<NewTaskInput["priority"], number> = {
  high: 1,
  medium: 3,
  low: 4,
};

const TABS = [
  { id: "today", label: "Today" },
  { id: "chat", label: "Chat" },
  { id: "approvals", label: "Approvals" },
  { id: "tasks", label: "Tasks" },
  { id: "calendar", label: "Calendar" },
  { id: "knowledge", label: "Knowledge" },
  { id: "insights", label: "Insights" },
  { id: "tools", label: "Tools" },
  { id: "settings", label: "Settings" },
  { id: "diagnostics", label: "Diagnostics" },
] as const;

type TabId = (typeof TABS)[number]["id"];

const EMPTY_TASKS: { items: ApiTask[] } = { items: [] };
const EMPTY_APPROVALS: { items: ApiApproval[] } = { items: [] };
const EMPTY_TIMELINE: { items: ApiScheduleItem[] } = { items: [] };
const EMPTY_CONFLICTS: { items: unknown[] } = { items: [] };
const EMPTY_INTERESTS: { items: Interest[] } = { items: [] };
const EMPTY_CONVERSATIONS: ConversationSummary[] = [];
const EMPTY_DIAGNOSTICS: DiagnosticRun[] = [];
const EMPTY_ANALYTICS: AnalyticsResponse = { metric: "Activity", points: [] };
const EMPTY_GRAPH: GraphResponse = { nodes: [], edges: [] };

function readTab(): TabId {
  if (typeof window === "undefined") return "today";
  const id = window.location.hash.replace(/^#/, "");
  return TABS.some((tab) => tab.id === id) ? (id as TabId) : "today";
}

function toChatMessages(messages: ConversationMessage[]): ChatMessage[] {
  return messages
    .filter((message) => message.role === "user" || message.role === "assistant")
    .map((message) => ({
      id: message.id,
      role: message.role as ChatMessage["role"],
      content: message.content,
      created_at: message.created_at ?? new Date().toISOString(),
    }));
}

export function App() {
  const [authed, setAuthed] = useState(isAuthenticated);
  const [tab, setTabState] = useState<TabId>(readTab);
  const [themeMode, setThemeMode] = useState<ThemeMode>(readThemeMode);
  const [messages, setMessages] = useState<ChatMessage[]>([]);
  const [activeConversationId, setActiveConversationId] = useState<string | null>(null);
  const [chatStatus, setChatStatus] = useState<ChatStatus>("idle");
  const [chatError, setChatError] = useState<string | null>(null);
  const [chatBusy, setChatBusy] = useState(false);
  const [chatReload, setChatReload] = useState(0);
  const [selectedDomain, setSelectedDomain] = useState<string | null>(null);
  const [weather, setWeather] = useState<WeatherSettings>({ location: "", units: "metric" });
  const [interests, setInterests] = useState<Interest[]>([]);
  const [actionError, setActionError] = useState<string | null>(null);
  const [decision, setDecision] = useState<DecisionState | null>(null);
  const [decisionBusy, setDecisionBusy] = useState(false);
  const [taskBusy, setTaskBusy] = useState(false);
  const [taskError, setTaskError] = useState<string | null>(null);
  const [review, setReview] = useState<CodeReviewResult | null>(null);
  const [reviewBusy, setReviewBusy] = useState(false);
  const [reviewError, setReviewError] = useState<string | null>(null);
  const [plan, setPlan] = useState<AgentPlanResult | null>(null);
  const [planBusy, setPlanBusy] = useState(false);
  const [planError, setPlanError] = useState<string | null>(null);
  const [diagnosticBusy, setDiagnosticBusy] = useState(false);
  const [diagnosticError, setDiagnosticError] = useState<string | null>(null);
  const online = useOnlineStatus();
  const [toolNotice, setToolNotice] = useState<string | null>(null);
  const [lastUpdatedAt, setLastUpdatedAt] = useState<string | null>(null);
  const [completedIds, setCompletedIds] = useState<string[]>([]);
  const [helpOpen, setHelpOpen] = useState(false);
  const panelRef = useRef<HTMLElement | null>(null);
  const { toasts, notify, dismiss } = useToasts();

  const tasksData = useApiData<{ items: ApiTask[] }>("/v1/tasks", EMPTY_TASKS, authed);
  const approvalsData = useApiData<{ items: ApiApproval[] }>(
    "/v1/approvals?status_filter=pending",
    EMPTY_APPROVALS,
    authed,
  );
  const timelineData = useApiData<{ items: ApiScheduleItem[] }>(
    "/v1/schedule/timeline",
    EMPTY_TIMELINE,
    authed,
  );
  const conflictsData = useApiData<{ items: unknown[] }>(
    "/v1/schedule/conflicts",
    EMPTY_CONFLICTS,
    authed,
  );
  const conversationsData = useApiData<ConversationSummary[]>(
    "/v1/conversations",
    EMPTY_CONVERSATIONS,
    authed,
  );
  const interestsData = useApiData<{ items: Interest[] }>(
    "/v1/interests",
    EMPTY_INTERESTS,
    authed,
  );
  const diagnosticsData = useApiData<DiagnosticRun[]>(
    "/v1/diagnostic/runs",
    EMPTY_DIAGNOSTICS,
    authed,
  );

  useEffect(() => {
    applyTheme(themeMode);
    if (themeMode !== "system" || typeof window.matchMedia !== "function") return;
    const media = window.matchMedia("(prefers-color-scheme: dark)");
    const onChange = () => applyTheme("system");
    media.addEventListener?.("change", onChange);
    return () => media.removeEventListener?.("change", onChange);
  }, [themeMode]);

  useEffect(() => {
    const onUnauthorized = () => setAuthed(false);
    window.addEventListener(UNAUTHORIZED_EVENT, onUnauthorized);
    return () => window.removeEventListener(UNAUTHORIZED_EVENT, onUnauthorized);
  }, []);

  useEffect(() => {
    const onHashChange = () => setTabState(readTab());
    window.addEventListener("hashchange", onHashChange);
    return () => window.removeEventListener("hashchange", onHashChange);
  }, []);

  useEffect(() => {
    setInterests(interestsData.data.items);
  }, [interestsData.data]);

  useEffect(() => {
    if (!activeConversationId) {
      setMessages([]);
      setChatStatus("idle");
      setChatError(null);
      return;
    }
    let cancelled = false;
    setChatStatus("loading");
    setChatError(null);
    apiFetch<ConversationDetail>(`/v1/conversations/${activeConversationId}`)
      .then((detail) => {
        if (!cancelled) {
          setMessages(toChatMessages(detail.messages));
          setChatStatus("ready");
        }
      })
      .catch((err: unknown) => {
        if (!cancelled) {
          setChatStatus("error");
          setChatError(err instanceof Error ? err.message : "Could not load conversation");
        }
      });
    return () => {
      cancelled = true;
    };
  }, [activeConversationId, authed, chatReload]);

  const navigate = useCallback((id: string) => {
    const next = TABS.find((entry) => entry.id === id);
    if (!next) return;
    setTabState(next.id);
    if (typeof window !== "undefined") {
      window.history.replaceState(null, "", `#${next.id}`);
    }
  }, []);

  const markUpdated = useCallback(() => {
    setLastUpdatedAt(new Date().toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" }));
  }, []);

  const refreshAll = useCallback(() => {
    tasksData.reload();
    approvalsData.reload();
    timelineData.reload();
    conflictsData.reload();
    conversationsData.reload();
    interestsData.reload();
    diagnosticsData.reload();
    setChatReload((current) => current + 1);
    markUpdated();
    notify("Updated", "success");
  }, [
    tasksData,
    approvalsData,
    timelineData,
    conflictsData,
    conversationsData,
    interestsData,
    diagnosticsData,
    markUpdated,
    notify,
  ]);

  const changeTheme = useCallback((mode: ThemeMode) => {
    storeThemeMode(mode);
    setThemeMode(mode);
  }, []);

  // Replay a short fade when the panel changes, without remounting it.
  useEffect(() => {
    const node = panelRef.current;
    if (!node) return;
    node.classList.remove("panel-enter");
    void node.offsetWidth;
    node.classList.add("panel-enter");
  }, [tab]);

  // Desktop keys: 1–9/0 jump to a tab, R refreshes, ? shows the list.
  useEffect(() => {
    if (!authed) return;
    const onKeyDown = (event: KeyboardEvent) => {
      if (event.defaultPrevented || event.metaKey || event.ctrlKey || event.altKey) return;
      const target = event.target as HTMLElement | null;
      if (
        target &&
        (target.isContentEditable || /^(INPUT|TEXTAREA|SELECT)$/.test(target.tagName))
      ) {
        return;
      }
      if (decision || helpOpen) return;
      if (event.key === "?") {
        event.preventDefault();
        setHelpOpen(true);
        return;
      }
      if (event.key.toLowerCase() === "r") {
        event.preventDefault();
        refreshAll();
        return;
      }
      const index = event.key === "0" ? 9 : Number(event.key) - 1;
      if (Number.isInteger(index) && index >= 0 && index < TABS.length) {
        event.preventDefault();
        const next = TABS[index];
        if (next) navigate(next.id);
      }
    };
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, [authed, decision, helpOpen, navigate, refreshAll]);

  const tasks = useMemo<Task[]>(
    () =>
      tasksData.data.items.map((task) => ({
        id: task.id,
        title: task.title,
        priority: PRIORITY_WORDS[task.priority] ?? "medium",
        due: task.due_date ?? undefined,
        done: task.status === "done" || completedIds.includes(task.id),
      })),
    [tasksData.data, completedIds],
  );

  const requests = useMemo<ApprovalRequest[]>(
    () =>
      approvalsData.data.items
        .filter((request) => request.status === "pending")
        .map((request) => ({
          id: request.id,
          action_type: request.action_type,
          tier: Math.max(0, Math.min(3, request.tier)) as ApprovalRequest["tier"],
          status: "pending",
          summary: request.summary,
          batch_id: request.batch_id ?? undefined,
          dimensions: {
            risk: request.risk_score,
            urgency: request.urgency_score,
            scope: request.scope_score,
          },
          created_at: request.created_at ?? new Date().toISOString(),
        })),
    [approvalsData.data],
  );

  const events = useMemo<CalendarEvent[]>(
    () =>
      timelineData.data.items
        .filter((item) => item.kind === "event")
        .map(({ id, title, start, end }) => ({ id, title, start, end })),
    [timelineData.data],
  );

  const upcomingEvents = useMemo(
    () => events.filter((event) => new Date(event.start).getTime() >= Date.now()),
    [events],
  );
  const openTasks = tasks.filter((task) => !task.done).length;
  const loadError =
    tasksData.error ??
    approvalsData.error ??
    timelineData.error ??
    conflictsData.error ??
    conversationsData.error ??
    interestsData.error ??
    diagnosticsData.error;

  const completeTask = useCallback(
    async (id: string) => {
      const current = tasks.find((task) => task.id === id);
      if (!current || current.done) return;
      setTaskError(null);
      // Tick at once; roll back if the gateway rejects the write.
      setCompletedIds((prev) => (prev.includes(id) ? prev : [...prev, id]));
      try {
        await apiFetch(`/v1/tasks/${id}/complete`, { method: "POST" });
        markUpdated();
        notify(`Task completed: ${current.title}`, "success");
      } catch (err) {
        setCompletedIds((prev) => prev.filter((entry) => entry !== id));
        const message = err instanceof Error ? err.message : "Could not complete the task";
        setTaskError(message);
        notify(message, "error");
      } finally {
        tasksData.reload();
      }
    },
    [tasks, tasksData, markUpdated, notify],
  );

  const createTask = useCallback(
    async (input: NewTaskInput): Promise<boolean> => {
      setTaskBusy(true);
      setTaskError(null);
      try {
        await apiFetch("/v1/tasks", {
          method: "POST",
          body: JSON.stringify({
            title: input.title,
            priority: PRIORITY_NUMBERS[input.priority],
            due_date: input.due ? `${input.due}T00:00:00` : null,
          }),
        });
        tasksData.reload();
        markUpdated();
        notify(`Task added: ${input.title}`, "success");
        return true;
      } catch (err) {
        setTaskError(err instanceof Error ? err.message : "Could not create the task");
        return false;
      } finally {
        setTaskBusy(false);
      }
    },
    [tasksData, markUpdated, notify],
  );

  const openDecision = useCallback((request: ApprovalRequest, action: "approve" | "reject") => {
    setActionError(null);
    setDecision({ request, action });
  }, []);

  const openBatchDecision = useCallback(
    (batchId: string, items: ApprovalRequest[], action: "approve" | "reject") => {
      const strongest = items.reduce((best, item) => (item.tier > best.tier ? item : best), items[0]);
      if (!strongest) return;
      setActionError(null);
      setDecision({
        request: {
          ...strongest,
          id: batchId,
          summary: `${items.length} requests in this batch — ${strongest.summary}`,
        },
        action,
        batchId,
      });
    },
    [],
  );

  const decide = useCallback(
    async (
      id: string,
      action: "approve" | "reject",
      factors: DecisionFactors = {},
      batchId?: string,
    ) => {
      setDecisionBusy(true);
      setActionError(null);
      try {
        const path = batchId
          ? `/v1/batches/${batchId}/${action}-all`
          : `/v1/approvals/${id}/${action}`;
        await apiFetch(path, {
          method: "POST",
          body: JSON.stringify(factors),
        });
        setDecision(null);
        approvalsData.reload();
        markUpdated();
        notify(action === "approve" ? "Request approved" : "Request rejected", "success");
      } catch (err) {
        setActionError(err instanceof Error ? err.message : "Approval action failed");
      } finally {
        setDecisionBusy(false);
      }
    },
    [approvalsData, markUpdated, notify],
  );

  const runReview = useCallback(async (input: { toolId: string; jobId?: string }) => {
    setReviewBusy(true);
    setReviewError(null);
    try {
      const result = await apiFetch<CodeReviewResult>("/v1/code-review/run", {
        method: "POST",
        body: JSON.stringify({
          tool_id: input.toolId,
          ...(input.jobId ? { job_id: input.jobId } : {}),
        }),
      });
      setReview(result);
    } catch (err) {
      setReviewError(err instanceof Error ? err.message : "Code review failed");
    } finally {
      setReviewBusy(false);
    }
  }, []);

  const createPlan = useCallback(async (goal: string) => {
    setPlanBusy(true);
    setPlanError(null);
    try {
      const result = await apiFetch<AgentPlanResult>("/v1/agent/plan", {
        method: "POST",
        body: JSON.stringify({ goal }),
      });
      setPlan(result);
    } catch (err) {
      setPlanError(err instanceof Error ? err.message : "Could not create the plan");
    } finally {
      setPlanBusy(false);
    }
  }, []);

  const runDiagnostic = useCallback(async () => {
    setDiagnosticBusy(true);
    setDiagnosticError(null);
    try {
      await apiFetch("/v1/diagnostic/run", {
        method: "POST",
        body: JSON.stringify({ trigger: "manual" }),
      });
      diagnosticsData.reload();
      markUpdated();
      notify("Diagnostic run complete", "success");
    } catch (err) {
      setDiagnosticError(err instanceof Error ? err.message : "Could not start diagnostics");
    } finally {
      setDiagnosticBusy(false);
    }
  }, [diagnosticsData, markUpdated, notify]);

  const send = useCallback(
    async (content: string): Promise<boolean> => {
      setChatBusy(true);
      setChatError(null);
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
          body: JSON.stringify({
            message: content,
            ...(activeConversationId ? { conversation_id: activeConversationId } : {}),
          }),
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
        conversationsData.reload();
        if (!activeConversationId) {
          setActiveConversationId(String(reply.conversation_id));
        } else {
          setChatReload((current) => current + 1);
        }
        return true;
      } catch (err) {
        setChatError(err instanceof Error ? err.message : "Could not reach Mike");
        return false;
      } finally {
        setChatBusy(false);
      }
    },
    [activeConversationId, conversationsData],
  );

  const startNewConversation = useCallback(() => {
    setActiveConversationId(null);
    setMessages([]);
    setChatStatus("idle");
    setChatError(null);
  }, []);

  const selectConversation = useCallback((id: string) => {
    setMessages([]);
    setChatError(null);
    setActiveConversationId(id);
  }, []);

  const refreshConversations = useCallback(() => {
    conversationsData.reload();
    if (activeConversationId) setChatReload((current) => current + 1);
  }, [activeConversationId, conversationsData]);

  const signOut = useCallback(() => {
    logout();
    setDecision(null);
    setAuthed(false);
  }, []);

  if (!authed) {
    return <LoginScreen onAuthenticated={() => setAuthed(true)} />;
  }

  const tabs = TABS.map((entry) => ({
    ...entry,
    badge:
      entry.id === "approvals"
        ? requests.length
        : entry.id === "tasks"
          ? openTasks
          : undefined,
  }));

  return (
    <main className="app">
      <header className="app-header">
        <div className="brand">
          <span className="brand-mark" aria-hidden="true">
            M
          </span>
          <div>
            <h1>Mike</h1>
            <p className="brand-subtitle">Local assistant</p>
          </div>
        </div>
        <div className="app-header-actions">
          <span
            className={`status-pill${online ? "" : " status-pill-offline"}`}
            title={online ? "Network available" : "Offline mode"}
          >
            {online ? "Online" : "Offline"}
          </span>
          <ThemeToggle mode={themeMode} onChange={changeTheme} />
          <ReminderBell
            onOpen={(item) => navigate(item.kind === "calendar" ? "calendar" : "tasks")}
          />
          {lastUpdatedAt && <span className="updated-at">Updated {lastUpdatedAt}</span>}
          <button
            type="button"
            className="link-button"
            title="Keyboard shortcuts (?)"
            onClick={() => setHelpOpen(true)}
          >
            Keys
          </button>
          <button type="button" className="button button-secondary" onClick={refreshAll}>
            Refresh
          </button>
          <button type="button" className="link-button" onClick={signOut}>
            Sign out
          </button>
        </div>
      </header>

      <Tabs tabs={tabs} active={tab} onChange={navigate} ariaLabel="Mike sections" />

      {!online && (
        <div className="app-alert app-alert-offline" role="status">
          <span>You are offline. Cached data stays visible; writes will fail until the connection returns.</span>
        </div>
      )}

      {loadError && (
        <div className="app-alert" role="alert">
          <span>Some panels are offline. Showing the last known data where possible.</span>
          <button type="button" className="button button-secondary" onClick={refreshAll}>
            Retry all
          </button>
        </div>
      )}

      {actionError && !decision && (
        <div className="app-alert app-alert-error" role="alert">
          <span>{actionError}</span>
          <button type="button" className="button button-secondary" onClick={() => setActionError(null)}>
            Dismiss
          </button>
        </div>
      )}

      <section
        ref={panelRef}
        id={`panel-${tab}`}
        role="tabpanel"
        aria-labelledby={`tab-${tab}`}
        className="app-panel"
        tabIndex={0}
      >
        {tab === "today" && (
          <TodayPanel
            pendingApprovals={requests.length}
            openTasks={openTasks}
            events={upcomingEvents}
            conflicts={conflictsData.data.items.length}
            loading={tasksData.status === "loading" || approvalsData.status === "loading"}
            onNavigate={navigate}
          />
        )}

        {tab === "chat" && (
          <div className="panel-stack">
            <div className="page-heading">
              <div>
                <p className="eyebrow">Conversation</p>
                <h2>Chat with Mike</h2>
                <p className="page-subtitle">Ask about your day, drafts, tasks or local knowledge.</p>
              </div>
            </div>
            <div className="chat-workspace">
              <ConversationList
                conversations={conversationsData.data}
                activeId={activeConversationId}
                status={conversationsData.status}
                error={conversationsData.error}
                onSelect={selectConversation}
                onNew={startNewConversation}
                onRefresh={refreshConversations}
              />
              <section className="card chat-card">
                {chatError && chatStatus !== "error" && (
                  <div className="app-alert app-alert-error" role="alert">
                    <span>{chatError}</span>
                    <button
                      type="button"
                      className="button button-secondary"
                      onClick={() => setChatError(null)}
                    >
                      Dismiss
                    </button>
                  </div>
                )}
                {chatStatus === "error" ? (
                  <PanelState
                    status="error"
                    title="Could not load the conversation"
                    message={chatError ?? undefined}
                    onRetry={refreshConversations}
                  />
                ) : chatStatus === "loading" && messages.length === 0 ? (
                  <PanelState status="loading" title="Loading conversation…" />
                ) : (
                  <Chat messages={messages} onSend={send} busy={chatBusy} />
                )}
              </section>
            </div>
          </div>
        )}

        {tab === "approvals" && (
          <div className="panel-stack">
            <div className="page-heading">
              <div>
                <p className="eyebrow">Decisions</p>
                <h2>Approvals</h2>
                <p className="page-subtitle">Review what Mike wants to do before it happens.</p>
              </div>
              <button type="button" className="button button-secondary" onClick={approvalsData.reload}>
                Refresh
              </button>
            </div>
            {approvalsData.status === "loading" && requests.length === 0 ? (
              <PanelState status="loading" title="Loading approvals…" />
            ) : approvalsData.status === "error" ? (
              <PanelState
                status="error"
                message={approvalsData.error ?? undefined}
                onRetry={approvalsData.reload}
              />
            ) : requests.length === 0 ? (
              <PanelState
                status="empty"
                title="No approvals waiting"
                message="New requests will appear here as Mike proposes actions."
                action={{ label: "Refresh", onClick: approvalsData.reload }}
              />
            ) : (
              <ApprovalDashboard
                requests={requests}
                onApprove={(id) => {
                  const request = requests.find((entry) => entry.id === id);
                  if (request) openDecision(request, "approve");
                }}
                onReject={(id) => {
                  const request = requests.find((entry) => entry.id === id);
                  if (request) openDecision(request, "reject");
                }}
                onApproveBatch={(batchId, items) => openBatchDecision(batchId, items, "approve")}
                onRejectBatch={(batchId, items) => openBatchDecision(batchId, items, "reject")}
              />
            )}
          </div>
        )}

        {tab === "tasks" && (
          <div className="panel-stack">
            <div className="page-heading">
              <div>
                <p className="eyebrow">Focus</p>
                <h2>Tasks</h2>
                <p className="page-subtitle">What is open, what is done, and what is next.</p>
              </div>
            </div>
            <section className="card">
              <h3>New task</h3>
              <TaskComposer
                onCreate={(input) => createTask(input)}
                busy={taskBusy}
                error={taskError}
              />
            </section>
            {tasksData.status === "loading" && tasks.length === 0 ? (
              <PanelState status="loading" title="Loading tasks…" />
            ) : tasksData.status === "error" ? (
              <PanelState status="error" message={tasksData.error ?? undefined} onRetry={tasksData.reload} />
            ) : tasks.length === 0 ? (
              <PanelState
                status="empty"
                title="No tasks yet"
                message="Use the form above to add the first task."
                action={{
                  label: "Add the first task",
                  onClick: () => document.getElementById("new-task-title")?.focus(),
                }}
              />
            ) : (
              <section className="card">
                <TaskList tasks={tasks} onToggle={(id) => void completeTask(id)} />
              </section>
            )}
          </div>
        )}

        {tab === "calendar" && (
          <div className="panel-stack">
            <div className="page-heading">
              <div>
                <p className="eyebrow">Time</p>
                <h2>Calendar</h2>
                <p className="page-subtitle">Events, flexible activities and conflicts.</p>
              </div>
            </div>
            <div className="panel-grid">
              <section className="card">
                <h3>Calendar</h3>
                {timelineData.status === "loading" ? (
                  <PanelState status="loading" title="Loading calendar…" />
                ) : timelineData.status === "error" ? (
                  <PanelState
                    status="error"
                    message={timelineData.error ?? undefined}
                    onRetry={timelineData.reload}
                  />
                ) : events.length === 0 ? (
                  <PanelState
                    status="empty"
                    title="No events"
                    message="Confirmed calendar events will appear here."
                  />
                ) : (
                  <CalendarPanel events={events} />
                )}
              </section>
              <section className="card">
                <h3>Unified schedule</h3>
                <SchedulePanel />
              </section>
            </div>
          </div>
        )}

        {tab === "knowledge" && (
          <div className="panel-stack">
            <div className="page-heading">
              <div>
                <p className="eyebrow">Memory</p>
                <h2>Knowledge</h2>
                <p className="page-subtitle">Domains, relationships and everything Mike has stored.</p>
              </div>
            </div>
            <div className="panel-grid">
              <section className="card">
                <h3>Domains</h3>
                <DomainBrowser domains={[]} selectedId={selectedDomain} onSelect={setSelectedDomain} />
                <p className="panel-hint">The gateway does not expose knowledge-domain reads yet.</p>
              </section>
              <section className="card">
                <h3>Knowledge graph</h3>
                <GraphViz graph={EMPTY_GRAPH} />
                <p className="panel-hint">The gateway does not expose knowledge-graph reads yet.</p>
              </section>
            </div>
          </div>
        )}

        {tab === "insights" && (
          <div className="panel-stack">
            <div className="page-heading">
              <div>
                <p className="eyebrow">Signals</p>
                <h2>Insights</h2>
                <p className="page-subtitle">Activity, reviews and the current plan.</p>
              </div>
            </div>
            <div className="panel-grid">
              <section className="card">
                <h3>Activity</h3>
                <AnalyticsCharts data={EMPTY_ANALYTICS} />
                <p className="panel-hint">The gateway does not expose analytics reads yet.</p>
              </section>
              <section className="card">
                <h3>Code review</h3>
                <CodeReviewRunner
                  result={review}
                  busy={reviewBusy}
                  error={reviewError}
                  onRun={(input) => void runReview(input)}
                />
              </section>
            </div>
            <section className="card">
              <h3>Agent plan</h3>
              <PlannerPanel
                plan={plan}
                busy={planBusy}
                error={planError}
                onCreate={(goal) => void createPlan(goal)}
              />
            </section>
          </div>
        )}

        {tab === "tools" && (
          <div className="panel-stack">
            <div className="page-heading">
              <div>
                <p className="eyebrow">Utilities</p>
                <h2>Tools</h2>
                <p className="page-subtitle">Search and add material without leaving the app.</p>
              </div>
            </div>
            <div className="panel-grid">
              <section className="card">
                <h3>Search feedback</h3>
                <FeedbackSearch
                  onSearch={(query) =>
                    setToolNotice(`Feedback search is not exposed by the gateway (query: ${query}).`)
                  }
                />
                {toolNotice && (
                  <p className="panel-hint" role="status">
                    {toolNotice}
                  </p>
                )}
              </section>
              <section className="card">
                <h3>Add files</h3>
                <UploadWidget
                  onUpload={(files) =>
                    setToolNotice(`${files.length} file(s) selected. Knowledge upload is not exposed by the gateway.`)
                  }
                />
              </section>
            </div>
          </div>
        )}

        {tab === "settings" && (
          <div className="panel-stack">
            <div className="page-heading">
              <div>
                <p className="eyebrow">Preferences</p>
                <h2>Settings</h2>
                <p className="page-subtitle">Tune what Mike knows about you.</p>
              </div>
            </div>
            <section className="card">
              <div className="card-heading">
                <div>
                  <p className="eyebrow">Appearance</p>
                  <h3>Theme</h3>
                </div>
                <ThemeToggle mode={themeMode} onChange={changeTheme} />
              </div>
              <p className="panel-hint">Auto follows your operating system; Light and Dark override it.</p>
            </section>
            <section className="card">
              <TelegramLink />
            </section>
            <section className="card">
              <h3>Interests and weather</h3>
              {interestsData.status === "loading" ? (
                <PanelState status="loading" title="Loading interests…" />
              ) : interestsData.status === "error" ? (
                <PanelState
                  status="error"
                  message={interestsData.error ?? undefined}
                  onRetry={interestsData.reload}
                />
              ) : (
                <>
                  <SettingsPanel
                    interests={interests}
                    weather={weather}
                    onInterestChange={setInterests}
                    onWeatherChange={setWeather}
                  />
                  {interests.length === 0 && (
                    <PanelState
                      status="empty"
                      title="No interests configured"
                      message="Approved interest discoveries will appear here."
                    />
                  )}
                </>
              )}
              <p className="panel-hint">
                Interest values are read from the gateway; weight edits and weather stay local to this session.
              </p>
            </section>
          </div>
        )}

        {tab === "diagnostics" && (
          <div className="panel-stack">
            <div className="page-heading">
              <div>
                <p className="eyebrow">System</p>
                <h2>Diagnostics</h2>
                <p className="page-subtitle">Trace activity and check the health of the local stack.</p>
              </div>
            </div>
            <section className="card">
              <DiagnosticRuns
                runs={diagnosticsData.data}
                status={diagnosticsData.status}
                error={diagnosticError ?? diagnosticsData.error}
                busy={diagnosticBusy}
                onRun={() => void runDiagnostic()}
                onRefresh={diagnosticsData.reload}
              />
            </section>
            <section className="card">
              <DebugPanel traces={[]} userTier={0} />
              <p className="panel-hint">
                Trace reads are not exposed by the gateway; the debug panel remains Tier 3-gated.
              </p>
            </section>
          </div>
        )}
      </section>

      <Toasts toasts={toasts} onDismiss={dismiss} />

      {helpOpen && <ShortcutHelp onClose={() => setHelpOpen(false)} />}

      {decision && (
        <ApprovalDecisionDialog
          request={decision.request}
          action={decision.action}
          busy={decisionBusy}
          error={actionError}
          onCancel={() => {
            setDecision(null);
            setActionError(null);
          }}
          onConfirm={(factors) =>
            void decide(decision.request.id, decision.action, factors, decision.batchId)
          }
        />
      )}
    </main>
  );
}
