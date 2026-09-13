"""Shared enumerations and string-literal types used across services and models.

Values mirror ARCHITECTURE.md section 2 (column descriptions) and section 4.3
(tier floors, action types).
"""

from __future__ import annotations

from enum import StrEnum
from typing import Literal


class UserRole(StrEnum):
    ADMIN = "admin"
    USER = "user"


class ApprovalTier:
    """Numeric tier constants (approval_request.tier)."""

    AUTO = 0
    QUICK = 1
    STANDARD = 2
    ESCALATED = 3
    ALL: tuple[int, ...] = (0, 1, 2, 3)


class ApprovalStatus(StrEnum):
    PENDING = "pending"
    APPROVED = "approved"
    REJECTED = "rejected"
    EXPIRED = "expired"


class BatchStatus(StrEnum):
    PENDING = "pending"
    APPROVED = "approved"
    REJECTED = "rejected"
    EXPIRED = "expired"
    PARTIAL = "partial"


class RiskLevel(StrEnum):
    LOW = "low"
    MEDIUM = "medium"
    HIGH = "high"


class KnowledgeItemType(StrEnum):
    NOTE = "note"
    MEETING = "meeting"
    IDEA = "idea"
    DECISION = "decision"
    REFERENCE = "reference"
    AUTO_DISCOVERED = "auto_discovered"
    UPLOADED_PDF = "uploaded_pdf"
    UPLOADED_DOCX = "uploaded_docx"
    CONVERSATION_SUMMARY = "conversation_summary"
    CODE_REVIEW = "code_review"
    OTHER = "other"


class KnowledgeItemStatus(StrEnum):
    ACTIVE = "active"
    ARCHIVED = "archived"
    STAGED = "staged"


class KnowledgeFormat(StrEnum):
    MD = "md"
    TXT = "txt"
    PDF = "pdf"
    DOCX = "docx"
    PNG = "png"
    JPG = "jpg"
    MP3 = "mp3"
    OTHER = "other"


class KnowledgeSource(StrEnum):
    MANUAL = "manual"
    UPLOADED = "uploaded"
    AUTO_DISCOVERED = "auto_discovered"
    CONVERSATION = "conversation"
    NEWS = "news"
    EXTERNAL = "external"


class InterestSource(StrEnum):
    MANUAL = "manual"
    AUTO_DISCOVERED = "auto_discovered"


class OutboxStatus(StrEnum):
    PENDING = "pending"
    SENDING = "sending"
    SENT = "sent"
    FAILED = "failed"


class TaskStatus(StrEnum):
    BACKLOG = "backlog"
    TODO = "todo"
    IN_PROGRESS = "in_progress"
    BLOCKED = "blocked"
    DONE = "done"
    CANCELLED = "cancelled"


class TaskPriority:
    LOW = 1
    MEDIUM = 2
    HIGH = 3
    CRITICAL = 4


class BuilderJobStatus(StrEnum):
    QUEUED = "queued"
    GENERATING = "generating"
    TESTING = "testing"
    BUILDING = "building"
    AWAITING_APPROVAL = "awaiting_approval"
    COMPLETED = "completed"
    FAILED = "failed"


class ToolStatus(StrEnum):
    BUILDING = "building"
    RUNNING = "running"
    STOPPED = "stopped"
    ERROR = "error"


class SummaryStatus(StrEnum):
    UNSUMMARIZED = "unsummarized"
    PENDING = "pending"
    STAGED = "staged"
    SAVED = "saved"


class PatchType(StrEnum):
    BUGFIX = "bugfix"
    SECURITY = "security"
    PERF = "perf"
    REFACTOR = "refactor"


class PatchApplyStatus(StrEnum):
    PROPOSED = "proposed"
    APPLYING = "applying"
    APPLIED = "applied"
    FAILED = "failed"
    REVERTED = "reverted"


class DiagnosticStatus(StrEnum):
    RUNNING = "running"
    PASSED = "pass"
    WARN = "warn"
    FAIL = "fail"


class MetricBucket(StrEnum):
    HOURLY = "hourly"
    DAILY = "daily"
    WEEKLY = "weekly"
    MONTHLY = "monthly"


class RelationshipType(StrEnum):
    REFERENCES = "references"
    PARENT_OF = "parent_of"
    RELATED_TO = "related_to"
    SUPERSEDES = "supersedes"
    DISCUSSES = "discusses"


class ExtractedBy(StrEnum):
    MANUAL = "manual"
    LLM = "llm"


ConversationChannel = Literal["ui", "telegram", "voice"]
ApprovalChannel = Literal["ui", "telegram", "auto"]
UserRoleLiteral = Literal["admin", "user"]
ActionType = str  # action_type enum values live in approval/actions.py (single source of truth)
