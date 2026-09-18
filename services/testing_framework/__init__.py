"""Testing Framework (P2-T22, Enhancement 10).

Mock stack (Ollama/Telegram/SMTP/IMAP), scenario library covering the five
mandatory flows, soft assertion library, and HTML report generation.
"""

from services.testing_framework.assertions import (
    AssertionFailure,
    AssertionLibrary,
    ExpectationError,
)
from services.testing_framework.mocks import (
    ImapMail,
    MockImapClient,
    MockOllama,
    MockSmtpClient,
    MockTelegramBot,
    OllamaCall,
    TelegramOutbound,
    mock_ollama_fn,
)
from services.testing_framework.report import (
    HtmlReport,
    ScenarioResult,
    ScenarioStatus,
)

__all__ = [
    "AssertionFailure",
    "AssertionLibrary",
    "ExpectationError",
    "HtmlReport",
    "ImapMail",
    "MockImapClient",
    "MockOllama",
    "MockSmtpClient",
    "MockTelegramBot",
    "OllamaCall",
    "ScenarioResult",
    "ScenarioStatus",
    "TelegramOutbound",
    "mock_ollama_fn",
]
