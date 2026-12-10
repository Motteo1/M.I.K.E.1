"""ORM models for all 34 PostgreSQL tables (P2-T02).

Grouping mirrors ARCHITECTURE.md section 2 subsections:
- auth            2.1  user, auth_token
- personalization 2.2  interest_keyword, user_location, weather_cache, notification_rule
- comms           2.3  outbox_message, inbox_message
- approval        2.4  approval_batch, approval_request
- audit           2.5  audit_log
- news_search     2.6  news_item, search_query, search_result
- knowledge       2.7  knowledge_domain/item/relationship/entity
- tools_builder   2.8  registered_tool, builder_job, tool_function
- conversation    2.9  conversation, conversation_message
- calendar        2.10 calendar_account, calendar_event, scheduled_activity
- task            2.11 task
- diagnostics     2.12 system_patch, diagnostic_run
- analytics       2.13 usage_metric
- docgen          2.14 document_template, generated_document
- codereview      2.15 code_review
- agent           2.16 agent_plan
- trace           2.17 trace_log
"""

from mike_common.db.models.agent import AgentPlan
from mike_common.db.models.analytics import JournalEntry, UsageMetric
from mike_common.db.models.approval import ApprovalBatch, ApprovalRequest
from mike_common.db.models.audit import AuditLog
from mike_common.db.models.auth import AuthToken, TelegramLinkCode, User
from mike_common.db.models.calendar import (
    CalendarAccount,
    CalendarEvent,
    MeetingBrief,
    ScheduledActivity,
)
from mike_common.db.models.codereview import CodeReview
from mike_common.db.models.comms import InboxMessage, OutboxMessage
from mike_common.db.models.conversation import Conversation, ConversationMessage
from mike_common.db.models.decision import DecisionSession
from mike_common.db.models.diagnostics import DiagnosticRun, SystemPatch
from mike_common.db.models.docgen import DocumentTemplate, GeneratedDocument
from mike_common.db.models.knowledge import (
    KbCurationRun,
    KnowledgeDomain,
    KnowledgeEntity,
    KnowledgeItem,
    KnowledgeRelationship,
)
from mike_common.db.models.news_search import NewsItem, SearchQuery, SearchResult
from mike_common.db.models.personalization import (
    InterestKeyword,
    NotificationRule,
    UserLocation,
    WeatherCache,
)
from mike_common.db.models.red_team import RedTeamRun
from mike_common.db.models.research import ResearchSession
from mike_common.db.models.task import Task
from mike_common.db.models.tools_builder import BuilderJob, RegisteredTool, ToolFunction
from mike_common.db.models.trace import TraceLog
from mike_common.db.models.weekly_review import WeeklyReview

# Spec order for auditability: 17 groups, 35 tables (34 spec + scheduled_activity)
ALL_MODEL_CLASSES: tuple[type, ...] = (
    User,
    AuthToken,                      # 2.1 (2)
    TelegramLinkCode,               # 2.1 (P6 channel wiring: one-time link code)
    InterestKeyword,
    UserLocation,
    WeatherCache,
    NotificationRule,               # 2.2 (4)
    OutboxMessage,
    InboxMessage,                   # 2.3 (2)
    ApprovalBatch,
    ApprovalRequest,                # 2.4 (2)
    AuditLog,                       # 2.5 (1)
    NewsItem,
    SearchQuery,
    SearchResult,                   # 2.6 (3)
    KnowledgeDomain,
    KnowledgeItem,
    KnowledgeRelationship,
    KnowledgeEntity,                # 2.7 (4)
    KbCurationRun,                  # 2.7 (P7-T03 curator run)
    RegisteredTool,
    BuilderJob,
    ToolFunction,                   # 2.8 (3)
    Conversation,
    ConversationMessage,            # 2.9 (2)
    CalendarAccount,
    CalendarEvent,
    ScheduledActivity,              # 2.10 (3 — incl. schedule manager P6-T08)
    MeetingBrief,                   # 2.10 (P7-T02 meeting prep)
    Task,                           # 2.11 (1)
    SystemPatch,
    DiagnosticRun,                  # 2.12 (2)
    UsageMetric,                    # 2.13 (1)
    JournalEntry,                   # 2.13 (P7-T04 reflection entry)
    ResearchSession,                # 2.13 (P7-T05 research session)
    DecisionSession,                # 2.13 (P7-T06 decision session)
    RedTeamRun,                     # 2.12 (P7-T07 red-team run)
    WeeklyReview,                   # 2.13 (P7-T08 weekly review)
    DocumentTemplate,
    GeneratedDocument,              # 2.14 (2)
    CodeReview,                     # 2.15 (1)
    AgentPlan,                      # 2.16 (1)
    TraceLog,                       # 2.17 (1)
)

__all__ = ["ALL_MODEL_CLASSES", "AgentPlan", "ApprovalBatch", "ApprovalRequest", "AuditLog", "AuthToken", "BuilderJob", "CalendarAccount", "CalendarEvent", "CodeReview", "Conversation", "ConversationMessage", "DecisionSession", "DiagnosticRun", "DocumentTemplate", "GeneratedDocument", "InboxMessage", "InterestKeyword", "JournalEntry", "KbCurationRun", "KnowledgeDomain", "KnowledgeEntity", "KnowledgeItem", "KnowledgeRelationship", "MeetingBrief", "NewsItem", "NotificationRule", "OutboxMessage", "RedTeamRun", "RegisteredTool", "ResearchSession", "ScheduledActivity", "SearchQuery", "SearchResult", "SystemPatch", "Task", "TelegramLinkCode", "ToolFunction", "TraceLog", "UsageMetric", "User", "UserLocation", "WeatherCache", "WeeklyReview"]
