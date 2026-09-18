"""HTML scenario reports (P2-T22).

``HtmlReport`` renders scenario outcomes as a self-contained HTML document
(QA artifact generation; Enhancement 10).
"""

from __future__ import annotations

import enum
import html
from dataclasses import dataclass, field
from pathlib import Path  # noqa: TC003 - runtime use in write()

__all__ = ["HtmlReport", "ScenarioResult", "ScenarioStatus"]


class ScenarioStatus(enum.StrEnum):
    PASSED = "PASS"
    FAILED = "FAIL"


@dataclass(frozen=True)
class ScenarioResult:
    name: str
    status: ScenarioStatus
    steps_ok: int
    steps_total: int
    assertions: int
    duration_ms: int
    failures: list[str] = field(default_factory=list)


class HtmlReport:
    def __init__(self, *, results: list[ScenarioResult], title: str = "Mike — Scenario Report") -> None:
        self._results = list(results)
        self._title = title

    @property
    def passed(self) -> int:
        return sum(1 for r in self._results if r.status is ScenarioStatus.PASSED)

    @property
    def failed(self) -> int:
        return sum(1 for r in self._results if r.status is ScenarioStatus.FAILED)

    def render(self) -> str:
        rows: list[str] = []
        for r in self._results:
            status = html.escape(r.status.value)
            failure_html = ""
            if r.failures:
                items = "".join(f"<li>{html.escape(f)}</li>" for f in r.failures)
                failure_html = f"<ul class='failures'>{items}</ul>"
            rows.append(
                "<tr>"
                f"<td>{html.escape(r.name)}</td>"
                f"<td class='{status.lower()}'>{status}</td>"
                f"<td>{r.steps_ok}/{r.steps_total}</td>"
                f"<td>{r.assertions}</td>"
                f"<td>{r.duration_ms} ms</td>"
                f"<td>{failure_html}</td>"
                "</tr>"
            )
        summary = (
            f"<p class='summary'>{self.passed} passed, {self.failed} failed "
            f"of {len(self._results)} scenarios</p>"
        )
        return (
            "<!DOCTYPE html>\n"
            "<html lang='en'><head><meta charset='utf-8'>"
            f"<title>{html.escape(self._title)}</title>"
            "<style>"
            "body{font-family:system-ui,sans-serif;margin:2rem}"
            "table{border-collapse:collapse;width:100%}"
            "th,td{border:1px solid #d8dadf;padding:6px 10px;text-align:left}"
            "th{background:#f5f6f8}"
            ".pass{color:#1a7f37;font-weight:700}"
            ".fail{color:#cf222e;font-weight:700}"
            "ul.failures{color:#cf222e;margin:0;padding-left:1.2rem}"
            "</style>"
            f"</head><body><h1>{html.escape(self._title)}</h1>"
            f"{summary}"
            "<table><thead><tr><th>Scenario</th><th>Status</th><th>Steps</th>"
            "<th>Assertions</th><th>Duration</th><th>Failures</th></tr></thead>"
            f"<tbody>{''.join(rows)}</tbody></table>"
            "</body></html>"
        )

    def write(self, path: Path) -> None:
        path.write_text(self.render(), encoding="utf-8")
