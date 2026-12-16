from __future__ import annotations

import re
from dataclasses import dataclass
from html.parser import HTMLParser
from pathlib import Path

from docx import Document as DocxDocument
from pypdf import PdfReader

from .chunking import repair_text_encoding


@dataclass(frozen=True)
class ExtractionResult:
    text: str
    status: str
    warnings: list[str]
    page_count: int | None = None


class _HTMLTextParser(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.parts: list[str] = []
        self._ignored = 0

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag.lower() in {"script", "style", "noscript"}:
            self._ignored += 1
        elif not self._ignored and tag.lower() in {"p", "div", "h1", "h2", "h3", "h4", "li", "br"}:
            self.parts.append("\n")

    def handle_endtag(self, tag: str) -> None:
        if tag.lower() in {"script", "style", "noscript"} and self._ignored:
            self._ignored -= 1
        elif not self._ignored and tag.lower() in {"p", "div", "h1", "h2", "h3", "h4", "li"}:
            self.parts.append("\n")

    def handle_data(self, data: str) -> None:
        if not self._ignored:
            self.parts.append(data)


def _clean(text: str) -> str:
    return re.sub(r"\n{3,}", "\n\n", re.sub(r"[ \t]+", " ", repair_text_encoding(text))).strip()


def _result(text: str, warnings: list[str], page_count: int | None = None) -> ExtractionResult:
    cleaned = _clean(text)
    if not cleaned:
        warnings.append("Aucun texte exploitable n'a Ã©tÃ© extrait.")
        return ExtractionResult("", "failed", warnings, page_count)
    status = "incomplete" if warnings else "succeeded"
    return ExtractionResult(cleaned, status, warnings, page_count)


def extract_file(path: Path, content_type: str) -> ExtractionResult:
    suffix = path.suffix.lower()
    if content_type == "application/pdf" or suffix == ".pdf":
        reader = PdfReader(str(path))
        warnings: list[str] = []
        pages: list[str] = []
        for index, page in enumerate(reader.pages, start=1):
            page_text = page.extract_text() or ""
            if not page_text.strip():
                warnings.append(f"La page {index} ne contient aucun texte extractible.")
            pages.append(page_text)
        return _result("\n\n".join(pages), warnings, len(reader.pages))

    if content_type == "application/vnd.openxmlformats-officedocument.wordprocessingml.document" or suffix == ".docx":
        document = DocxDocument(str(path))
        warnings = []
        parts: list[str] = []
        for paragraph in document.paragraphs:
            value = paragraph.text.strip()
            if value:
                # Les styles Heading conservent la structure utile au RAG.
                if paragraph.style and paragraph.style.name.lower().startswith("heading"):
                    parts.append(f"\n{value}\n")
                else:
                    parts.append(value)
        for table in document.tables:
            for row in table.rows:
                cells = [cell.text.strip() for cell in row.cells]
                if any(cells):
                    parts.append(" | ".join(cells))
        return _result("\n".join(parts), warnings)

    if content_type == "text/html" or suffix in {".html", ".htm"}:
        parser = _HTMLTextParser()
        parser.feed(path.read_text(encoding="utf-8", errors="replace"))
        return _result("".join(parser.parts), [])

    return _result(path.read_text(encoding="utf-8", errors="replace"), [])

