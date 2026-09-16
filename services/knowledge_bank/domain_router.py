"""Domain classification for the Knowledge Bank.

Auto-classifies content into the 7 system domains defined in
ARCHITECTURE.md §2.7 (knowledge_domain table).

System domains (is_system=True):
    Inbox, Projects, Interests, Reference, Auto-Discovered, Archive, Uploads
"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class DomainClassification:
    """Result of classifying a piece of content into a KB domain."""

    domain_name: str
    is_system: bool
    confidence: float


# Ordered list of (keyword pattern, domain_name, is_system).
# First match wins. Patterns are case-insensitive substring matches
# augmented with a small word-boundary regex for topic words below.
_SYSTEM_DOMAINS = frozenset({"Inbox", "Projects", "Interests", "Reference", "Auto-Discovered", "Archive", "Uploads"})

# Simple keyword → domain mapping (checked first, highest priority).
_KEYWORD_RULES: list[tuple[str, str, bool]] = [
    # System domain hints
    ("auto-discovered", "Auto-Discovered", True),
    ("auto discovered", "Auto-Discovered", True),
    ("uploaded", "Uploads", True),
    ("archive", "Archive", True),
    ("inbox", "Inbox", True),
    # User domain hints
    ("project", "Projects", False),
    ("project alpha", "Projects", False),
    ("health", "Health", False),
    ("interest", "Interests", False),
    ("reference", "Reference", False),
    ("api reference", "Reference", False),
    ("docx", "Documents", False),
    ("report", "Reports", False),
    ("meeting", "Meetings", False),
    ("decision", "Decisions", False),
    ("note", "Notes", False),
]

# Topic word → domain fallback (used when no keyword matches).
_TOPIC_RULES: list[tuple[str, str, bool]] = [
    ("project", "Projects", False),
    ("health", "Health", False),
    ("interest", "Interests", False),
    ("reference", "Reference", False),
    ("design", "Projects", False),
    ("meeting", "Meetings", False),
    ("decision", "Decisions", False),
    ("report", "Reports", False),
    ("note", "Notes", False),
    ("doc", "Documents", False),
    ("code", "Projects", False),
    ("architecture", "Reference", False),
    ("api", "Reference", False),
]


def _contains_any(text: str, patterns: list[str]) -> bool:
    lower = text.lower()
    return any(p in lower for p in patterns)


class DomainRouter:
    """Classifies subject strings into KB domains.

    Usage:
        router = DomainRouter(system_domains=("Inbox", "Archive"))
        result = router.classify(subject="Project Alpha design doc")
        assert result.domain_name == "Projects"
    """

    def __init__(self, system_domains: tuple[str, ...] = ("Inbox", "Archive")) -> None:
        self._system_domains = set(system_domains)

    def classify(self, subject: str, content_hint: str = "") -> DomainClassification:
        """Classify a subject (and optional content hint) into a domain.

        Args:
            subject: The title/subject of the knowledge item.
            content_hint: Optional extra text from the content body.

        Returns:
            DomainClassification with domain_name, is_system flag, and confidence.
        """
        text = f"{subject}\n{content_hint}".lower()

        # 1) Keyword rules (ordered, first match wins)
        for pattern, domain, is_system in _KEYWORD_RULES:
            if pattern in text:
                return DomainClassification(
                    domain_name=domain,
                    is_system=is_system and domain in self._system_domains,
                    confidence=0.85,
                )

        # 2) Topic word fallback via substring match (broadest net, lowest confidence).
        for word, domain, is_system in _TOPIC_RULES:
            if word in text:
                return DomainClassification(
                    domain_name=domain,
                    is_system=is_system and domain in self._system_domains,
                    confidence=0.6,
                )

        # 3) Default to Inbox (system domain, low confidence)
        return DomainClassification(
            domain_name="Inbox",
            is_system=True,
            confidence=0.3,
        )

    def classify_subject_only(self, subject: str) -> DomainClassification:
        """Classify using subject only (no content hint).

        Provided for callers that only have a title.
        """
        return self.classify(subject, content_hint="")
