"""Create uploadable TXT/HTML files from the official collected corpus."""

from __future__ import annotations

import argparse
import html
import json
import re
from pathlib import Path

from docx import Document
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import getSampleStyleSheet
from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer


def repair_text_encoding(text: str) -> str:
    markers = ("Ã", "Â", "â", "ð", "�")
    for _ in range(2):
        if not any(marker in text for marker in markers):
            break
        try:
            candidate = text.encode("cp1252").decode("utf-8")
        except (UnicodeEncodeError, UnicodeDecodeError):
            break
        if sum(candidate.count(marker) for marker in markers) >= sum(text.count(marker) for marker in markers):
            break
        text = candidate
    return text


def safe_name(value: str) -> str:
    value = re.sub(r"[^A-Za-z0-9_-]+", "-", value).strip("-")
    return value[:80] or "document"


def export(corpus: dict, output_dir: Path, fmt: str) -> int:
    output_dir.mkdir(parents=True, exist_ok=True)
    count = 0
    for document in corpus.get("documents", []):
        text = repair_text_encoding((document.get("text") or "").strip())
        if not text:
            continue
        stem = f"{document.get('institution', 'source').lower()}-{safe_name(document.get('title', document['id']))}-{document['id']}"
        if fmt in {"txt", "both"}:
            content = (
                f"Titre: {document.get('title', '')}\n"
                f"Établissement: {document.get('institution', '')}\n"
                f"Source officielle: {document.get('source_url', '')}\n\n{text}\n"
            )
            (output_dir / f"{stem}.txt").write_text(content, encoding="utf-8")
            count += 1
        if fmt in {"html", "both"}:
            page = (
                "<!doctype html><html lang=\"fr\"><head><meta charset=\"utf-8\">"
                f"<title>{html.escape(document.get('title', 'Document officiel'))}</title></head><body>"
                f"<h1>{html.escape(document.get('title', 'Document officiel'))}</h1>"
                f"<p><strong>Établissement :</strong> {html.escape(document.get('institution', ''))}</p>"
                f"<p><strong>Source :</strong> <a href=\"{html.escape(document.get('source_url', ''))}\">{html.escape(document.get('source_url', ''))}</a></p>"
                f"<p>{html.escape(text).replace(chr(10), '<br>')}</p></body></html>"
            )
            (output_dir / f"{stem}.html").write_text(page, encoding="utf-8")
            count += 1
        if fmt in {"docx", "both"}:
            doc = Document()
            doc.add_heading(document.get("title", "Document officiel"), level=1)
            doc.add_paragraph(f"Établissement : {document.get('institution', '')}")
            doc.add_paragraph(f"Source officielle : {document.get('source_url', '')}")
            doc.add_paragraph(text)
            doc.save(output_dir / f"{stem}.docx")
            count += 1
        if fmt in {"pdf", "both"}:
            pdf = SimpleDocTemplate(str(output_dir / f"{stem}.pdf"), pagesize=A4)
            styles = getSampleStyleSheet()
            story = [
                Paragraph(html.escape(document.get("title", "Document officiel")), styles["Title"]),
                Spacer(1, 12),
                Paragraph(html.escape(f"Établissement : {document.get('institution', '')}"), styles["Normal"]),
                Paragraph(html.escape(f"Source officielle : {document.get('source_url', '')}"), styles["Normal"]),
                Spacer(1, 12),
                Paragraph(html.escape(text).replace("\n", "<br/>"), styles["BodyText"]),
            ]
            pdf.build(story)
            count += 1
    return count


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("input", type=Path)
    parser.add_argument("--output-dir", type=Path, default=Path("../docs/official-upload-files"))
    parser.add_argument("--format", choices=("txt", "html", "docx", "pdf", "both"), default="both")
    args = parser.parse_args()
    corpus = json.loads(args.input.read_text(encoding="utf-8-sig"))
    count = export(corpus, args.output_dir, args.format)
    print(f"{count} files created in {args.output_dir}")


if __name__ == "__main__":
    main()
