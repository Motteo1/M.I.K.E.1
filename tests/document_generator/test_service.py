"""Document Generation Service tests (P2-T16, ARCHITECTURE.md §2.14, §3.12).

Acceptance: "Produces valid PDF; ≥ 50KB output; variables interpolated
correctly".  Real renderers run: Jinja2 (HTML/MD/DOCX body), python-docx,
python-pptx, WeasyPrint (PDF).  Storage is a dict-backed template registry
and an output directory under tmp_path — no Postgres, no object store.
"""

from __future__ import annotations

import io
import uuid
import zipfile
from typing import Any

import pytest
from PyPDF2 import PdfReader

from services.document_generator.service import (
    DocumentGenerator,
    DocumentValidationError,
    Template,
    TemplateRegistry,
)


@pytest.fixture()
def registry() -> TemplateRegistry:
    return TemplateRegistry()


@pytest.fixture()
def gen(registry: TemplateRegistry, tmp_path: Any) -> DocumentGenerator:
    return DocumentGenerator(registry=registry, output_dir=tmp_path)


def _register(
    registry: TemplateRegistry,
    *,
    fmt: str,
    content: str,
    schema: dict[str, str] | None = None,
    name: str = "T",
) -> Template:
    return registry.create(
        user_id=uuid.uuid4(),
        name=name,
        output_format=fmt,
        template_content=content,
        variables_schema=schema or {},
    )


class TestTemplateRegistry:
    def test_create_template(self, registry: TemplateRegistry) -> None:
        t = _register(registry, fmt="html", content="<h1>{{ title }}</h1>")
        assert t.output_format == "html"
        assert t.variables_schema == {}

    def test_create_validates_format(self, registry: TemplateRegistry) -> None:
        with pytest.raises(DocumentValidationError):
            _register(registry, fmt="rtf", content="x")

    def test_create_validates_jinja2_syntax(self, registry: TemplateRegistry) -> None:
        with pytest.raises(DocumentValidationError):
            _register(registry, fmt="html", content="{% if x %}")  # unclosed tag

    def test_get_missing_raises(self, registry: TemplateRegistry) -> None:
        with pytest.raises(KeyError):
            registry.get(uuid.uuid4())

    def test_list_by_user(self, registry: TemplateRegistry) -> None:
        u1, u2 = uuid.uuid4(), uuid.uuid4()
        registry.create(user_id=u1, name="a", output_format="md", template_content="x")
        registry.create(user_id=u2, name="b", output_format="md", template_content="y")
        assert [t.name for t in registry.list_for_user(u1)] == ["a"]

    def test_variables_schema_required_keys(self, registry: TemplateRegistry) -> None:
        t = _register(
            registry,
            fmt="md",
            content="# {{ title }} — {{ body }}",
            schema={"title": "string", "body": "string"},
        )
        assert set(t.variables_schema) == {"title", "body"}


class TestMarkdownAndHtml:
    def test_md_interpolates_variables(self, gen: DocumentGenerator, registry: TemplateRegistry) -> None:
        t = _register(registry, fmt="md", content="# {{ title }}\n\n{{ body }}")
        doc = gen.generate(
            user_id=uuid.uuid4(),
            title="Q3 Report",
            output_format="md",
            input_data={"title": "Q3 Report", "body": "Revenue up."},
            template_id=t.id,
        )
        assert doc.file_size_bytes > 0
        text = doc.read_text()
        assert "# Q3 Report" in text
        assert "Revenue up." in text

    def test_html_interpolates_variables(self, gen: DocumentGenerator, registry: TemplateRegistry) -> None:
        t = _register(registry, fmt="html", content="<h1>{{ title }}</h1><p>{{ body }}</p>")
        doc = gen.generate(
            user_id=uuid.uuid4(),
            title="X",
            output_format="html",
            input_data={"title": "Hello", "body": "World"},
            template_id=t.id,
        )
        assert "<h1>Hello</h1>" in doc.read_text()

    def test_missing_variable_raises(self, gen: DocumentGenerator, registry: TemplateRegistry) -> None:
        t = _register(registry, fmt="md", content="{{ title }} {{ absent_var }}")
        with pytest.raises(DocumentValidationError):
            gen.generate(
                user_id=uuid.uuid4(),
                title="X",
                output_format="md",
                input_data={"title": "X"},
                template_id=t.id,
            )

    def test_invalid_input_against_schema(self, gen: DocumentGenerator, registry: TemplateRegistry) -> None:
        t = _register(registry, fmt="md", content="{{ title }}", schema={"title": "string"})
        with pytest.raises(DocumentValidationError):
            gen.generate(
                user_id=uuid.uuid4(),
                title="X",
                output_format="md",
                input_data={"title": 123},
                template_id=t.id,
            )

    def test_no_template_uses_default_wrapper(self, gen: DocumentGenerator) -> None:
        doc = gen.generate(
            user_id=uuid.uuid4(),
            title="Plain note",
            output_format="md",
            input_data={"body": "hello"},
        )
        text = doc.read_text()
        assert "Plain note" in text
        assert "hello" in text


class TestDocx:
    def test_docx_produces_valid_zip(self, gen: DocumentGenerator, registry: TemplateRegistry) -> None:
        t = _register(registry, fmt="docx", content="{{ title }}\n{{ body }}")
        doc = gen.generate(
            user_id=uuid.uuid4(),
            title="D",
            output_format="docx",
            input_data={"title": "Doc Title", "body": "Doc body text"},
            template_id=t.id,
        )
        data = doc.read_bytes()
        assert zipfile.is_zipfile(io.BytesIO(data))

    def test_docx_interpolates_text(self, gen: DocumentGenerator, registry: TemplateRegistry) -> None:
        import docx as docx_module

        t = _register(registry, fmt="docx", content="{{ title }}\n{{ body }}")
        doc = gen.generate(
            user_id=uuid.uuid4(),
            title="D",
            output_format="docx",
            input_data={"title": "Interpolated Heading", "body": "Interpolated body"},
            template_id=t.id,
        )
        document = docx_module.Document(io.BytesIO(doc.read_bytes()))
        all_text = "\n".join(p.text for p in document.paragraphs)
        assert "Interpolated Heading" in all_text
        assert "Interpolated body" in all_text


class TestPptx:
    def test_pptx_produces_valid_zip(self, gen: DocumentGenerator, registry: TemplateRegistry) -> None:
        t = _register(
            registry,
            fmt="pptx",
            content="{{ title }}\n{{ body }}",
            name="Deck",
        )
        doc = gen.generate(
            user_id=uuid.uuid4(),
            title="Deck",
            output_format="pptx",
            input_data={"title": "Slide One", "body": "Bullet content here"},
            template_id=t.id,
        )
        assert zipfile.is_zipfile(io.BytesIO(doc.read_bytes()))

    def test_pptx_contains_slide_text(self, gen: DocumentGenerator, registry: TemplateRegistry) -> None:
        from pptx import Presentation

        t = _register(registry, fmt="pptx", content="{{ title }}\n{{ body }}")
        doc = gen.generate(
            user_id=uuid.uuid4(),
            title="Deck",
            output_format="pptx",
            input_data={"title": "PPTX Title Slide", "body": "PPTX body"},
            template_id=t.id,
        )
        prs = Presentation(io.BytesIO(doc.read_bytes()))
        texts: list[str] = []
        for slide in prs.slides:
            for shape in slide.shapes:
                if shape.has_text_frame:
                    texts.append(shape.text_frame.text)
        joined = "\n".join(texts)
        assert "PPTX Title Slide" in joined
        assert "PPTX body" in joined


class TestPdf:
    def test_pdf_valid_and_interpolated(self, gen: DocumentGenerator, registry: TemplateRegistry) -> None:
        t = _register(registry, fmt="pdf", content="<h1>{{ title }}</h1><p>{{ body }}</p>")
        doc = gen.generate(
            user_id=uuid.uuid4(),
            title="Q3",
            output_format="pdf",
            input_data={"title": "PDF Heading", "body": "PDF body paragraph"},
            template_id=t.id,
        )
        data = doc.read_bytes()
        assert data.startswith(b"%PDF-")
        reader = PdfReader(io.BytesIO(data))
        text = "".join(page.extract_text() or "" for page in reader.pages)
        assert "PDF Heading" in text
        assert "PDF body paragraph" in text

    def test_pdf_at_least_50kb(self, gen: DocumentGenerator, registry: TemplateRegistry) -> None:
        filler = "<p>" + ("Lorem ipsum dolor sit amet, consectetur adipiscing elit, "
                          "sed do eiusmod tempor incididunt ut labore et dolore magna aliqua. " * 40) + "</p>"
        t = _register(registry, fmt="pdf", content="<h1>{{ title }}</h1>" + filler * 30)
        doc = gen.generate(
            user_id=uuid.uuid4(),
            title="Big",
            output_format="pdf",
            input_data={"title": "Big Document"},
            template_id=t.id,
        )
        assert doc.file_size_bytes >= 50 * 1024

    def test_pdf_no_template(self, gen: DocumentGenerator) -> None:
        doc = gen.generate(
            user_id=uuid.uuid4(),
            title="Bare",
            output_format="pdf",
            input_data={"body": "bare body"},
        )
        assert doc.read_bytes().startswith(b"%PDF-")


class TestGeneratedDocumentModel:
    def test_output_path_inside_dir(self, gen: DocumentGenerator) -> None:
        doc = gen.generate(
            user_id=uuid.uuid4(),
            title="P",
            output_format="md",
            input_data={"body": "x"},
        )
        assert str(doc.output_path).startswith(str(gen.output_dir))

    def test_approval_id_propagates(self, gen: DocumentGenerator) -> None:
        approval = uuid.uuid4()
        doc = gen.generate(
            user_id=uuid.uuid4(),
            title="A",
            output_format="md",
            input_data={"body": "x"},
            approval_id=approval,
        )
        assert doc.approval_id == approval

    def test_unknown_format_rejected(self, gen: DocumentGenerator) -> None:
        with pytest.raises(DocumentValidationError):
            gen.generate(
                user_id=uuid.uuid4(),
                title="X",
                output_format="rtf",
                input_data={},
            )

    def test_metadata_recorded(self, gen: DocumentGenerator) -> None:
        doc = gen.generate(
            user_id=uuid.uuid4(),
            title="M",
            output_format="md",
            input_data={"body": "x"},
        )
        assert doc.title == "M"
        assert doc.saved_to_knowledge_id is None
