"""P2-T03: PathValidator — traversal, symlink, absolute-escape, null bytes."""

from __future__ import annotations

import os
from pathlib import Path

import pytest

from mike_common.security.path_validator import (
    PathValidationError,
    PathValidator,
)

KB_ROOT = "/mike/data/knowledge-base"


@pytest.fixture()
def validator(tmp_path: Path) -> PathValidator:
    """Validator rooted at a real temp dir so symlink checks can run."""
    return PathValidator(allowed_root=str(tmp_path))


@pytest.fixture()
def kb_validator() -> PathValidator:
    return PathValidator(allowed_root=KB_ROOT)


class TestPathValidation:
    def test_simple_relative_path_ok(self, validator: PathValidator) -> None:
        resolved = validator.validate("projects/notes/a.md")
        assert str(resolved).startswith(str(validator.root))

    def test_nested_path_ok(self, validator: PathValidator) -> None:
        validator.validate("a/b/c/d/e.md")

    def test_dotdot_traversal_blocked(self, validator: PathValidator) -> None:
        with pytest.raises(PathValidationError, match="traversal"):
            validator.validate("../../etc/passwd")

    def test_dotdot_inside_still_blocked(self, validator: PathValidator) -> None:
        with pytest.raises(PathValidationError):
            validator.validate("projects/../../etc/passwd")

    def test_absolute_outside_root_blocked(self, validator: PathValidator) -> None:
        with pytest.raises(PathValidationError):
            validator.validate("/etc/passwd")

    def test_absolute_inside_root_ok(self, tmp_path: Path) -> None:
        v = PathValidator(allowed_root=str(tmp_path))
        v.validate(str(tmp_path / "ok.md"))

    def test_symlink_escape_blocked(self, validator: PathValidator, tmp_path: Path) -> None:
        outside = tmp_path.parent / "outside-secret.txt"
        outside.write_text("secret")
        link = tmp_path / "evil-link"
        link.symlink_to(outside)
        with pytest.raises(PathValidationError, match="symlink"):
            validator.validate("evil-link")

    def test_symlink_parent_component_blocked(
        self, validator: PathValidator, tmp_path: Path
    ) -> None:
        outside = tmp_path.parent / "outside-dir"
        outside.mkdir(exist_ok=True)
        link = tmp_path / "link-dir"
        link.symlink_to(outside, target_is_directory=True)
        with pytest.raises(PathValidationError, match="symlink"):
            validator.validate("link-dir/file.md")

    def test_null_byte_blocked(self, validator: PathValidator) -> None:
        with pytest.raises(PathValidationError):
            validator.validate("file\x00.md")

    def test_empty_path_rejected(self, validator: PathValidator) -> None:
        with pytest.raises(PathValidationError):
            validator.validate("")

    def test_dot_and_dotdot_alone_rejected(self, validator: PathValidator) -> None:
        with pytest.raises(PathValidationError):
            validator.validate(".")
        with pytest.raises(PathValidationError):
            validator.validate("..")

    def test_kb_root_never_allows_escape(self, kb_validator: PathValidator) -> None:
        """Spec: KB path writes must never escape the KB volume (P1-T12)."""
        attacks = [
            "../../../etc/shadow",
            "/mike/data/knowledge-staging/x.md",
            "notes/../../knowledge-staging/x.md",
            "notes/../../../mike/builder-workspace/x",
        ]
        for attack in attacks:
            with pytest.raises(PathValidationError):
                kb_validator.validate(attack)

    def test_returns_within_root_on_success(
        self, validator: PathValidator, tmp_path: Path
    ) -> None:
        out = validator.validate("sub/dir/file.md")
        resolved = Path(os.path.abspath(out))
        assert tmp_path == resolved or tmp_path in resolved.parents
