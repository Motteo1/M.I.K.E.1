"""Manifest / dependency generation (enhancement #3).

After code generation, scans Python imports to produce ``requirements.txt``,
``pyproject.toml``, and ``Dockerfile``.  Skips files that already exist in
the generated set (e.g. a user-supplied ``requirements.txt``).
"""

from __future__ import annotations

import ast
from typing import Final

from services.builder_agent.generator import GeneratedFile

__all__ = ["generate_manifest"]

# Best-effort mapping of common stdlib module names to skip
_STDLIB: Final[frozenset[str]] = frozenset({
    "abc", "ast", "base64", "bisect", "builtins", "calendar", "collections",
    "concurrent", "configparser", "contextlib", "copy", "csv", "ctypes",
    "dataclasses", "datetime", "decimal", "difflib", "email", "enum",
    "errno", "fcntl", "fileinput", "fnmatch", "fractions", "functools",
    "gc", "getpass", "glob", "gzip", "hashlib", "heapq", "hmac", "html",
    "http", "importlib", "inspect", "io", "ipaddress", "itertools", "json",
    "keyword", "logging", "lzma", "math", "multiprocessing", "numbers",
    "operator", "os", "pathlib", "pickle", "platform", "pprint", "queue",
    "random", "re", "secrets", "select", "shlex", "shutil", "signal",
    "site", "smtplib", "socket", "sqlite3", "ssl", "stat", "statistics",
    "string", "struct", "subprocess", "sys", "tempfile", "textwrap",
    "threading", "time", "timeit", "token", "tokenize", "traceback",
    "typing", "unittest", "urllib", "uuid", "venv", "warnings", "weakref",
    "xml", "zipfile", "zipimport",
})

# Common third-party → PyPI name mapping
_PYPI_MAP: Final[dict[str, str]] = {
    "fastapi": "fastapi",
    "pydantic": "pydantic",
    "uvicorn": "uvicorn",
    "httpx": "httpx",
    "sqlalchemy": "sqlalchemy",
    "flask": "flask",
    "django": "django",
    "requests": "requests",
    "numpy": "numpy",
    "pandas": "pandas",
    "celery": "celery",
    "redis": "redis",
    "pytest": "pytest",
    "ruff": "ruff",
    "structlog": "structlog",
    "jinja2": "jinja2",
    "passlib": "passlib",
    "python_jose": "python-jose",
    "pyjwt": "pyjwt",
    "alembic": "alembic",
    "rich": "rich",
    "click": "click",
    "typer": "typer",
}


def generate_manifest(files: list[GeneratedFile]) -> list[GeneratedFile]:
    """Scan generated files and emit requirements.txt, pyproject.toml, Dockerfile."""
    manifest: list[GeneratedFile] = []

    # Check if user already provided requirements.txt
    existing_reqs = {f.path for f in files if f.path == "requirements.txt"}
    existing_pyproject = {f.path for f in files if f.path == "pyproject.toml"}
    existing_dockerfile = {f.path for f in files if f.path == "Dockerfile"}

    # Collect all third-party imports from Python files
    all_imports: set[str] = set()
    for gf in files:
        if not gf.path.endswith(".py"):
            continue
        all_imports.update(_extract_imports(gf.content))

    # Filter to third-party only
    third_party = sorted(all_imports - _STDLIB)

    if not existing_reqs and third_party:
        req_content = "\n".join(third_party) + "\n"
        manifest.append(GeneratedFile(
            path="requirements.txt",
            content=req_content,
            sha256=_sha256(req_content),
        ))

    if not existing_pyproject and third_party:
        deps = "\n".join(f'    "{_PYPI_MAP.get(dep, dep)}",' for dep in third_party)
        pyproject = (
            '[build-system]\nrequires = ["setuptools>=68.0", "wheel"]\n'
            'build-backend = "setuptools.build_meta"\n\n'
            '[project]\nname = "app"\nversion = "0.1.0"\n'
            f"dependencies = [\n{deps}\n]\n"
        )
        manifest.append(GeneratedFile(
            path="pyproject.toml",
            content=pyproject,
            sha256=_sha256(pyproject),
        ))

    if not existing_dockerfile:
        dockerfile = (
            "FROM python:3.12-slim\n"
            "WORKDIR /app\n"
            "COPY . .\n"
        )
        if third_party:
            dockerfile += "RUN pip install --no-cache-dir -r requirements.txt\n"
        dockerfile += 'CMD ["python", "app.py"]\n'
        manifest.append(GeneratedFile(
            path="Dockerfile",
            content=dockerfile,
            sha256=_sha256(dockerfile),
        ))

    return manifest


def _extract_imports(source: str) -> set[str]:
    """Extract top-level module names from Python source imports."""
    modules: set[str] = set()
    try:
        tree = ast.parse(source)
    except SyntaxError:
        return modules
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                modules.add(alias.name.split(".")[0])
        elif isinstance(node, ast.ImportFrom) and node.module:
            modules.add(node.module.split(".")[0])
    return modules


def _sha256(content: str) -> str:
    import hashlib
    return hashlib.sha256(content.encode()).hexdigest()
