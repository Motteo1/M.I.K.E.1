"""Multi-file project generator backed by a local qwen2.5-coder endpoint.

The generator POSTs to an Ollama-compatible ``/api/generate`` endpoint,
expects a strict JSON ``{"files": [{path, content}, ...]}`` payload, and
refuses any path that escapes the workspace (traversal, absolute, UNC).
"""

from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass
from typing import Any

import httpx

_MAX_FILES = 200
_MAX_FILE_BYTES = 1 * 1024 * 1024  # 1 MB per generated file
_MAX_TOTAL_BYTES = 50 * 1024 * 1024  # 50 MB per job

_UNSAFE_PATH = re.compile(
    r"(^[/\\])"              # absolute path
    r"|(^|[/\\])\.\.($|[/\\])"  # any ".." segment
    r"|([\\/]{2,})"          # doubled separators
    r"|(^[A-Za-z]:)"         # drive letter
)


class GenerationError(Exception):
    """Raised when the LLM call fails or its output fails validation."""


@dataclass(frozen=True)
class GeneratedFile:
    path: str
    content: str
    sha256: str


@dataclass(frozen=True)
class GenerationResult:
    model: str
    files: tuple[GeneratedFile, ...]

    @property
    def total_bytes(self) -> int:
        return sum(len(f.content.encode()) for f in self.files)


def _validate_path(path: str) -> str:
    if not path or "\x00" in path:
        raise GenerationError(f"invalid path: {path!r}")
    if _UNSAFE_PATH.search(path):
        raise GenerationError(f"path traversal or absolute path rejected: {path!r}")
    return path


class ProjectGenerator:
    """Calls the local code-gen LLM and validates its structured output."""

    def __init__(
        self,
        *,
        base_url: str,
        model: str = "qwen2.5-coder",
        timeout_s: float = 120.0,
    ) -> None:
        self._base_url = base_url.rstrip("/")
        self._model = model
        self._timeout_s = timeout_s

    def _build_prompt(self, command: str, project_name: str) -> str:
        return (
            "You are a code generation assistant operating fully offline.\n"
            "Return ONLY a JSON object: {\"files\": [{\"path\": \"relative/path\", "
            "\"content\": \"...\"}, ...]}.\n"
            "Project name: " + project_name + "\n"
            "User request: " + command + "\n"
        )

    def generate(self, command: str, project_name: str) -> GenerationResult:
        payload = {
            "model": self._model,
            "prompt": self._build_prompt(command, project_name),
            "stream": False,
            "format": "json",
        }
        try:
            response = httpx.post(
                f"{self._base_url}/api/generate",
                json=payload,
                timeout=self._timeout_s,
            )
        except httpx.TimeoutException as exc:
            raise GenerationError(f"LLM request timed out after {self._timeout_s}s") from exc
        except httpx.HTTPError as exc:
            raise GenerationError(f"LLM request failed: {exc}") from exc

        if response.status_code != 200:
            raise GenerationError(f"LLM endpoint returned {response.status_code}")

        body: dict[str, Any]
        try:
            body = response.json()
        except ValueError as exc:
            raise GenerationError("LLM endpoint returned non-JSON body") from exc

        raw_text = str(body.get("response", ""))
        files = self._parse_files(raw_text)
        return GenerationResult(model=self._model, files=tuple(files))

    def _parse_files(self, raw_text: str) -> list[GeneratedFile]:
        try:
            parsed = json.loads(raw_text)
        except ValueError as exc:
            raise GenerationError("failed to parse LLM output as JSON") from exc

        if not isinstance(parsed, dict) or "files" not in parsed:
            raise GenerationError("failed to parse LLM output: missing 'files' key")
        entries = parsed["files"]
        if not isinstance(entries, list) or not entries:
            raise GenerationError("no files generated")

        total = 0
        out: list[GeneratedFile] = []
        for entry in entries:
            if not isinstance(entry, dict):
                raise GenerationError("failed to parse LLM output: non-object file entry")
            path = _validate_path(str(entry.get("path", "")))
            content = str(entry.get("content", ""))
            size = len(content.encode())
            total += size
            if size > _MAX_FILE_BYTES:
                raise GenerationError(f"generated file exceeds per-file limit: {path}")
            if len(out) >= _MAX_FILES:
                raise GenerationError("too many generated files")
            if total > _MAX_TOTAL_BYTES:
                raise GenerationError("generated payload exceeds total size limit")
            out.append(
                GeneratedFile(
                    path=path,
                    content=content,
                    sha256=hashlib.sha256(content.encode()).hexdigest(),
                )
            )
        return out
