export type Tier = 0 | 1 | 2 | 3;

export interface ApprovalRequest {
  id: string;
  action_type: string;
  tier: Tier;
  status: "pending" | "approved" | "rejected" | "expired";
  summary: string;
  batch_id?: string;
  dimensions: { risk: number; urgency: number; scope: number };
  created_at: string;
}

export interface ChatMessage {
  id: string;
  role: "user" | "assistant";
  content: string;
  created_at: string;
}

export interface ConversationSummary {
  id: string;
  title: string | null;
  message_count: number;
  started_at?: string | null;
  last_message_at?: string | null;
}

export interface ConversationMessage {
  id: string;
  role: string;
  content: string;
  channel?: string;
  created_at?: string | null;
}

export interface ConversationDetail extends ConversationSummary {
  messages: ConversationMessage[];
}

export interface KnowledgeDomain {
  id: string;
  name: string;
  parent_id?: string;
  item_count: number;
}

export interface Interest {
  id: string;
  keyword: string;
  weight: number;
}

export interface WeatherSettings {
  location: string;
  units: "metric" | "imperial";
}

export interface CalendarEvent {
  id: string;
  title: string;
  start: string;
  end: string;
}

export interface Task {
  id: string;
  title: string;
  priority: "low" | "medium" | "high";
  due?: string;
  done: boolean;
}

export interface TrendPoint {
  date: string;
  value: number;
}

export interface AnalyticsResponse {
  metric: string;
  points: TrendPoint[];
}

export interface GraphNode {
  id: string;
  label: string;
  group: string;
}

export interface GraphEdge {
  source: string;
  target: string;
  weight: number;
}

export interface GraphResponse {
  nodes: GraphNode[];
  edges: GraphEdge[];
}

export interface CodeReviewFinding {
  id: string;
  file: string;
  line: number;
  severity: "low" | "medium" | "high";
  message: string;
}

export interface AgentPlanStep {
  index: number;
  title: string;
  status: "pending" | "awaiting_approval" | "running" | "completed" | "failed";
  min_tier: Tier;
}

export interface TraceRecord {
  id: string;
  service: string;
  level: "debug" | "info" | "warn" | "error";
  event: string;
  timestamp: string;
}
