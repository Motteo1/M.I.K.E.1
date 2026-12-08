import { useCallback, useEffect, useMemo, useState } from "react";
import { UNAUTHORIZED_EVENT, apiFetch, isAuthenticated, logout } from "./api";
import { AgentPlanSteps } from "./components/AgentPlanSteps";
import { AnalyticsCharts } from "./components/AnalyticsCharts";
import { ApprovalDashboard } from "./components/ApprovalDashboard";
import { CalendarPanel } from "./components/CalendarPanel";
import { Chat } from "./components/Chat";
import { CodeReviewFindings } from "./components/CodeReviewFindings";
import { DebugPanel } from "./components/DebugPanel";
import { DomainBrowser } from "./components/DomainBrowser";
import { FeedbackSearch } from "./components/FeedbackSearch";
import { GraphViz } from "./components/GraphViz";
import { LoginScreen } from "./components/LoginScreen";
import { PanelState } from "./components/PanelState";
import { ReminderBell } from "./components/ReminderBell";
import { SchedulePanel } from "./components/SchedulePanel";
import { SettingsPanel } from "./components/SettingsPanel";
import { Tabs } from "./components/Tabs";
import { TaskList } from "./components/TaskList";
import { ThemeToggle } from "./components/ThemeToggle";
import { TodayPanel } from "./components/TodayPanel";
import { UploadWidget } from "./components/UploadWidget";
import { useApiData } from "./hooks/useApiData";
import {
  applyTheme,
  readThemeMode,
  storeThemeMode,
  type ThemeMode,
} from "./theme";
import type {
  ApprovalRequest,
  AnalyticsResponse,
  CalendarEvent,
  ChatMessage,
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

interface ApiScheduleItem extends CalendarEvent {
  kind: string;
}

const PRIORITY_WORDS = ["high", "high", "medium", "low", "low"] as const;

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
const EMPTY_ANALYTICS: AnalyticsResponse = { metric: "Activity", points: [] };
const EMPTY_GRAPH: GraphResponse = { nodes: [], edges: [] };

function readTab(): TabId {
  if (typeof window === "undefined") return "today";
  const id = window.location.hash.replace(/^#/, "");
  return TABS.some((tab) => tab.id === id) ? (id as TabId) : "today";
}

export function App() {
  const [authed, setAuthed] = useState(isAuthenticated);
  const [tab, setTabState] = useState<TabId>(readTab);
  const [themeMode, setThemeMode] = useState<ThemeMode>(readThemeMode);
  const [messages, setMessages] = useState<ChatMessage[]>([]);
  const [selectedDomain, setSelectedDomain] = useState<string | null>(null);
  const [weather, setWeather] = useState<WeatherSettings>({ location: "", units: "metric" });
  const [interests, setInterests] = useState<Interest[]>([]);
  const [actionError, setActionError] = useState<string | null>(null);
  const [toolNotice, setToolNotice] = useState<string | null>(null);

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
  const interestsData = useApiData<{ items: Interest[] }>(
    "/v1/interests",
    EMPTY_INTERESTS,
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

  const navigate = useCallback((id: string) => {
    const next = TABS.find((entry) => entry.id === id);
    if (!next) return;
    setTabState(next.id);
    if (typeof window !== "undefined") {
      window.history.replaceState(null, "", `#${next.id}`);
    }
  }, []);

  const refreshAll = useCallback(() => {
    tasksData.reload();
    approvalsData.reload();
    timelineData.reload();
    conflictsData.reload();
    interestsData.reload();
  }, [tasksData, approvalsData, timelineData, conflictsData, interestsData]);

  const changeTheme = useCallback((mode: ThemeMode) => {
    storeThemeMode(mode);
    setThemeMode(mode);
  }, []);

  const tasks = useMemo<Task[]>(
    () =>
      tasksData.data.items.map((task) => ({
        id: task.id,
        title: task.title,
        priority: PRIORITY_WORDS[task.priority] ?? "medium",
        due: task.due_date ?? undefined,
        done: task.status === "done",
      })),
    [tasksData.data],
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
    interestsData.error;

  const completeTask = useCallback(
    async (id: string) => {
      try {
        await apiFetch(`/v1/tasks/${id}/complete`, { method: "POST" });
      } catch {
        // 409 (already done) or offline — the refresh reconciles state.
      }
      tasksData.reload();
    },
    [tasksData],
  );

  const decide = useCallback(
    async (id: string, action: "approve" | "reject") => {
      setActionError(null);
      try {
        await apiFetch(`/v1/approvals/${id}/${action}`, {
          method: "POST",
          body: JSON.stringify({}),
        });
        approvalsData.reload();
      } catch (err) {
        setActionError(err instanceof Error ? err.message : "Approval action failed");
      }
    },
    [approvalsData],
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
      setMessages((prev) => [
        ...prev,
        {
          id: `err-${Date.now()}`,
          role: "assistant",
          content: "(offline — could not reach Mike)",
          created_at: new Date().toISOString(),
        },
      ]);
    }
  }, []);

  const signOut = useCallback(() => {
    logout();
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
          <span className="status-pill" title="Everything stays on this machine">
            Offline-first
          </span>
          <ThemeToggle mode={themeMode} onChange={changeTheme} />
          <ReminderBell />
          <button type="button" className="button button-secondary" onClick={refreshAll}>
            Refresh
          </button>
          <button type="button" className="link-button" onClick={signOut}>
            Sign out
          </button>
        </div>
      </header>

      <Tabs tabs={tabs} active={tab} onChange={navigate} ariaLabel="Mike sections" />

      {loadError && (
        <div className="app-alert" role="alert">
          <span>Some panels are offline. Showing the last known data where possible.</span>
          <button type="button" className="button button-secondary" onClick={refreshAll}>
            Retry all
          </button>
        </div>
      )}

      {actionError && (
        <div className="app-alert app-alert-error" role="alert">
          <span>{actionError}</span>
          <button type="button" className="button button-secondary" onClick={() => setActionError(null)}>
            Dismiss
          </button>
        </div>
      )}

      <section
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
            <section className="card">
              <Chat messages={messages} onSend={(content) => void send(content)} />
            </section>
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
              />
            ) : (
              <ApprovalDashboard
                requests={requests}
                onApprove={(id) => void decide(id, "approve")}
                onReject={(id) => void decide(id, "reject")}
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
            {tasksData.status === "loading" && tasks.length === 0 ? (
              <PanelState status="loading" title="Loading tasks…" />
            ) : tasksData.status === "error" ? (
              <PanelState status="error" message={tasksData.error ?? undefined} onRetry={tasksData.reload} />
            ) : tasks.length === 0 ? (
              <PanelState
                status="empty"
                title="No tasks yet"
                message="Tasks created in chat or from the API will appear here."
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
                <p className="panel-hint">No domain data is available from the current API.</p>
              </section>
              <section className="card">
                <h3>Knowledge graph</h3>
                <GraphViz graph={EMPTY_GRAPH} />
                <p className="panel-hint">Graph data will appear here when it is exposed.</p>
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
                <p className="panel-hint">No metrics yet.</p>
              </section>
              <section className="card">
                <h3>Code review</h3>
                <CodeReviewFindings findings={[]} />
                <p className="panel-hint">No findings to show.</p>
              </section>
            </div>
            <section className="card">
              <h3>Agent plan</h3>
              <AgentPlanSteps steps={[]} />
              <p className="panel-hint">No active plan.</p>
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
                  onSearch={(query) => setToolNotice(`Search is not connected in this build (query: ${query}).`)}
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
                    setToolNotice(`${files.length} file(s) selected. Upload is not connected in this build.`)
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
                      message="Interests added through the API will appear here."
                    />
                  )}
                </>
              )}
              <p className="panel-hint">Changes on this panel are local to this browser session for now.</p>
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
              <DebugPanel traces={[]} userTier={0} />
            </section>
          </div>
        )}
      </section>
    </main>
  );
}
