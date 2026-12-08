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
  status: "pending" | "awaiting_approval" | "running" | "completed" | "failed" | "skipped";
  min_tier: Tier;
}

export interface TraceRecord {
  id: string;
  service: string;
  level: "debug" | "info" | "warn" | "error";
  event: string;
  timestamp: string;
}

export interface CodeReviewResultFinding {
  severity: string;
  file: string;
  line: number;
  title: string;
  recommendation: string;
  code_snippet?: string;
}

export interface CodeReviewResult {
  review_id: string;
  tool_id: string;
  commit_hash: string;
  reviewer: string;
  overall_score: number;
  findings: CodeReviewResultFinding[];
  severity_distribution: Record<string, number>;
  summary: string;
}

export interface PlanStepPayload {
  index: number;
  title: string;
  status: string;
  min_approval_tier?: number;
}

export interface AgentPlanResult {
  plan_id: string;
  title: string;
  status: string;
  overall_progress: number;
  steps: PlanStepPayload[];
  created_at: string;
}

export interface DiagnosticRun {
  id: string;
  trigger: string;
  services_scanned: string[];
  scanners_run: string[];
  started_at?: string | null;
  completed_at?: string | null;
  total_findings: number;
  critical_findings: number;
  overall_status: string;
}
