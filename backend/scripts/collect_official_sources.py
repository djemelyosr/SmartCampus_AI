"""Collecte contrôlée des contenus publics IIT et ISB.

La collecte conserve l'URL, l'établissement, le titre, le texte extrait et un
checksum. Elle reste limitée aux domaines autorisés et ne publie jamais les
contenus automatiquement : une validation humaine est nécessaire avant le RAG.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import time
from io import BytesIO
from collections import deque
from datetime import UTC, datetime
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import urldefrag, urljoin, urlparse

import httpx
from pypdf import PdfReader


SEEDS = {"IIT": "https://iit.tn/", "ISB": "https://isb.tn/"}
ALLOWED_HOSTS = {"iit.tn", "www.iit.tn", "isb.tn", "www.isb.tn"}
SKIP_EXTENSIONS = {".jpg", ".jpeg", ".png", ".gif", ".svg", ".webp", ".css", ".js", ".ico", ".zip"}


class _HTMLTextParser(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.links: list[str] = []
        self.parts: list[str] = []
        self.title: list[str] = []
        # Number of open elements inside a boilerplate region. Tracking every
        # nested element is essential: a footer/header usually contains many
        # nested divs and matching only the first closing tag would hide or
        # leak arbitrary parts of the page.
        self._skip = 0
        self._in_title = False
        self._skip_tags = {"header", "footer", "nav", "aside", "form", "script", "style", "noscript", "template"}
        self._skip_name = re.compile(r"(?:nav|menu|footer|header|cookie|social|breadcrumb|language|langue)", re.I)
        self._void_tags = {"area", "base", "br", "col", "embed", "hr", "img", "input", "link", "meta", "param", "source", "track", "wbr"}

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        attributes = dict(attrs)
        if tag == "a" and attributes.get("href"):
            self.links.append(attributes["href"])
        if self._skip:
            if tag not in self._void_tags:
                self._skip += 1
            return
        marker = f"{attributes.get('id', '')} {' '.join(attributes.get('class', '').split())}"
        # Structural tags are reliable across both WordPress sites. Avoid
        # skipping arbitrary containers by class name: navigation classes are
        # often reused by the page wrapper and would hide the actual article.
        if tag in self._skip_tags:
            self._skip += 1
            return
        if tag == "title":
            self._in_title = True
        if tag in {"h1", "h2", "h3", "h4", "h5", "h6", "p", "li", "section", "article", "main", "br"}:
            self.parts.append("\n")

    def handle_endtag(self, tag: str) -> None:
        if self._skip:
            self._skip -= 1
            return
        if tag == "title":
            self._in_title = False
        if tag in {"h1", "h2", "h3", "h4", "h5", "h6", "p", "li", "section", "article", "main"}:
            self.parts.append("\n")

    def handle_data(self, data: str) -> None:
        if self._skip:
            return
        clean = re.sub(r"\s+", " ", data).strip()
        if not clean:
            return
        self.parts.append(clean)
        if self._in_title:
            self.title.append(clean)


def _repair_encoding(text: str) -> str:
    # Restore the curly apostrophe that the source occasionally emits as a
    # replacement glyph inside French contractions (for example L�Institut).
    text = re.sub(r"(?<=[A-Za-zÀ-ÿ])�(?=[A-Za-zÀ-ÿ])", "’", text)
    replacements = {
        "Ã‰": "É", "Ã©": "é", "Ã¨": "è", "Ãª": "ê", "Ã«": "ë",
        "Ã€": "À", "Ã ": "à", "Ã¢": "â", "Ã®": "î", "Ã¯": "ï",
        "Ã´": "ô", "Ã¹": "ù", "Ã»": "û", "Ã§": "ç", "â€™": "’",
        "â€œ": "“", "â€\x9d": "”", "â€“": "–", "â€”": "—",
    }
    for source, target in replacements.items():
        text = text.replace(source, target)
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


def canonical_url(candidate: str, base: str) -> str | None:
    url = urldefrag(urljoin(base, candidate))[0]
    parsed = urlparse(url)
    host = (parsed.hostname or "").lower()
    if parsed.scheme not in {"http", "https"} or host not in ALLOWED_HOSTS:
        return None
    if Path(parsed.path.lower()).suffix in SKIP_EXTENSIONS:
        return None
    return url


def extract_html(url: str, body: bytes, charset: str | None = None) -> tuple[str, str, list[str]]:
    parser = _HTMLTextParser()
    decoded = body.decode(charset or "utf-8", errors="replace")
    # Some legacy pages declare UTF-8 while containing Windows-1252
    # punctuation (curly apostrophes, dashes). Retry cp1252 when UTF-8
    # decoding introduced replacement characters, then repair mojibake.
    if "�" in decoded:
        fallback = body.decode("cp1252", errors="replace")
        if fallback.count("�") < decoded.count("�"):
            decoded = fallback
    parser.feed(_repair_encoding(decoded))
    title = " ".join(parser.title).strip() or urlparse(url).path.strip("/") or url
    lines: list[str] = []
    seen: set[str] = set()
    for part in "\n".join(parser.parts).splitlines():
        line = re.sub(r"\s+", " ", part).strip()
        if line and line not in seen:
            lines.append(line)
            seen.add(line)
    text = "\n\n".join(lines)
    links = [u for u in parser.links if u]
    return title[:300], text[:200_000], links


def extract_pdf(body: bytes) -> tuple[str, list[str]]:
    reader = PdfReader(BytesIO(body))
    pages: list[str] = []
    warnings: list[str] = []
    for index, page in enumerate(reader.pages, start=1):
        page_text = _repair_encoding(page.extract_text() or "").strip()
        if not page_text:
            warnings.append(f"page_{index}_sans_texte")
        if page_text:
            pages.append(page_text)
    return "\n\n".join(pages), warnings


def _document_id(url: str) -> str:
    return hashlib.sha256(url.encode("utf-8")).hexdigest()[:16]


def crawl(institution: str, seed: str, client: httpx.Client, max_pages: int, delay: float) -> tuple[list[dict], list[dict]]:
    queue: deque[str] = deque([seed])
    seen: set[str] = set()
    documents: list[dict] = []
    errors: list[dict] = []
    while queue and len(seen) < max_pages:
        url = queue.popleft()
        if url in seen:
            continue
        seen.add(url)
        try:
            response = client.get(url)
            response.raise_for_status()
            content_type = response.headers.get("content-type", "").split(";", 1)[0].lower()
            checksum = hashlib.sha256(response.content).hexdigest()
            if content_type == "text/html" or response.text.lstrip().lower().startswith("<!doctype html"):
                title, text, links = extract_html(str(response.url), response.content, response.encoding)
                for link in links:
                    next_url = canonical_url(link, str(response.url))
                    if next_url and next_url not in seen:
                        queue.append(next_url)
                if text:
                    documents.append({
                        "id": _document_id(str(response.url)),
                        "institution": institution,
                        "title": title,
                        "source_url": str(response.url),
                        "content_type": content_type or "text/html",
                        "text": text,
                        "checksum_sha256": checksum,
                        "fetched_at": datetime.now(UTC).isoformat(),
                        "synthetic": False,
                        "review_status": "pending_human_review",
                    })
            elif content_type == "application/pdf":
                text, warnings = extract_pdf(response.content)
                documents.append({
                    "id": _document_id(str(response.url)),
                    "institution": institution,
                    "title": Path(urlparse(str(response.url)).path).stem or str(response.url),
                    "source_url": str(response.url),
                    "content_type": content_type,
                    "text": text,
                    "checksum_sha256": checksum,
                    "fetched_at": datetime.now(UTC).isoformat(),
                    "synthetic": False,
                    "review_status": "pending_human_review" if text else "needs_pdf_text_extraction",
                    "extraction_warnings": warnings,
                })
        except (httpx.HTTPError, UnicodeError) as exc:
            errors.append({"institution": institution, "source_url": url, "error": str(exc)})
        if delay:
            time.sleep(delay)
    return documents, errors


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, default=Path("../docs/official-corpus.json"))
    parser.add_argument("--max-pages", type=int, default=200)
    parser.add_argument("--delay", type=float, default=0.25)
    args = parser.parse_args()
    args.output.parent.mkdir(parents=True, exist_ok=True)
    all_documents: list[dict] = []
    all_errors: list[dict] = []
    # A short per-request timeout prevents one unavailable page from blocking
    # the complete corpus generation. Failed URLs are kept in ``errors`` and
    # can be retried later with a larger timeout or a higher page limit.
    with httpx.Client(follow_redirects=True, timeout=8, headers={"User-Agent": "SmartCampusAI-official-corpus/1.0"}) as client:
        for institution, seed in SEEDS.items():
            docs, errors = crawl(institution, seed, client, args.max_pages, args.delay)
            all_documents.extend(docs)
            all_errors.extend(errors)
    payload = {
        "schema_version": "1.0",
        "created_at": datetime.now(UTC).isoformat(),
        "sources": SEEDS,
        "documents": all_documents,
        "errors": all_errors,
        "policy": "Official facts stay tied to source_url; synthetic language variants require human review.",
    }
    args.output.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(f"{len(all_documents)} documents collected; {len(all_errors)} errors -> {args.output}")


if __name__ == "__main__":
    main()
