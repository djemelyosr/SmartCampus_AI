from __future__ import annotations

import re
from dataclasses import dataclass


@dataclass(frozen=True)
class TextChunk:
    content: str
    index: int
    section: str | None
    start_char: int
    end_char: int


_SENTENCE_END = re.compile(r"(?<=[.!?;:。！？])\s+")
_MOJIBAKE_MARKERS = ("Ã", "Â", "â", "ð", "�")


def repair_text_encoding(text: str) -> str:
    """Répare les textes UTF-8 décodés par erreur comme Windows-1252."""
    current = text
    for _ in range(2):
        if not any(marker in current for marker in _MOJIBAKE_MARKERS):
            break
        try:
            candidate = current.encode("cp1252").decode("utf-8")
        except (UnicodeEncodeError, UnicodeDecodeError):
            break
        if sum(current.count(marker) for marker in _MOJIBAKE_MARKERS) <= sum(
            candidate.count(marker) for marker in _MOJIBAKE_MARKERS
        ):
            break
        current = candidate
    return current


def _is_heading(value: str) -> bool:
    heading = value.lstrip("# ").strip()
    if len(heading) > 180 or len([char for char in heading if char.isalpha()]) < 5:
        return False
    if heading.upper().startswith(("CHAPITRE ", "SECTION ", "PARTIE ")):
        return True
    letters = [char for char in heading if char.isalpha()]
    return all(char.isupper() for char in letters) and any(char in "|:-" for char in heading)


def _overlap_tail(value: str, overlap: int) -> str:
    """Keep complete sentence(s) for the next chunk's context.

    Character-based overlap can begin with half a word or half a sentence.
    Prefer the largest complete sentence suffix that fits the requested
    budget; a long sentence is only split by the word fallback below.
    """
    if overlap <= 0:
        return ""
    sentences = [part.strip() for part in _SENTENCE_END.split(value.strip()) if part.strip()]
    if not sentences:
        return ""
    selected: list[str] = []
    size = 0
    for sentence in reversed(sentences):
        candidate_size = len(sentence) if not selected else len(sentence) + 1 + size
        if candidate_size > overlap:
            break
        selected.insert(0, sentence)
        size = candidate_size
    return " ".join(selected)


def _split_long_paragraph(paragraph: str, max_chars: int, overlap: int) -> list[str]:
    if len(paragraph) <= max_chars:
        return [paragraph]
    sentences = [part.strip() for part in _SENTENCE_END.split(paragraph) if part.strip()]
    if len(sentences) == 1:
        words = paragraph.split()
        sentences = []
        current: list[str] = []
        for word in words:
            candidate = " ".join(current + [word])
            if current and len(candidate) > max_chars:
                sentences.append(" ".join(current))
                current = [word]
            else:
                current.append(word)
        if current:
            sentences.append(" ".join(current))

    pieces: list[str] = []
    current = ""
    for sentence in sentences:
        if len(sentence) > max_chars:
            for word in sentence.split():
                if current and len(current) + 1 + len(word) > max_chars:
                    pieces.append(current)
                    current = _overlap_tail(current, overlap)
                current = f"{current} {word}".strip()
            continue
        candidate = f"{current} {sentence}".strip()
        if current and len(candidate) > max_chars:
            pieces.append(current)
            current = _overlap_tail(current, overlap)
        current = f"{current} {sentence}".strip()
    if current:
        pieces.append(current)
    return pieces


def split_text(text: str, max_chars: int = 1200, overlap: int = 160) -> list[TextChunk]:
    if max_chars < 200 or overlap < 0 or overlap >= max_chars:
        raise ValueError("max_chars doit être >= 200 et overlap doit être inférieur à max_chars")
    text = repair_text_encoding(text)
    paragraphs = [p.strip() for p in re.split(r"\n\s*\n", text) if p.strip()]
    chunks: list[TextChunk] = []
    current = ""
    current_section: str | None = None
    cursor = 0

    def flush() -> None:
        nonlocal current, cursor
        if not current:
            return
        content = current.strip()
        start = text.find(content[:80], cursor)
        if start < 0:
            start = cursor
        end = start + len(content)
        chunks.append(TextChunk(content, len(chunks), current_section, start, end))
        cursor = max(start, end - overlap)
        current = ""

    for paragraph in paragraphs:
        if _is_heading(paragraph):
            if current:
                flush()
            current_section = paragraph.lstrip("# ").strip()
            current = current_section
            continue
        for piece in _split_long_paragraph(paragraph, max_chars, overlap):
            candidate = f"{current}\n\n{piece}".strip() if current else piece
            if current and len(candidate) > max_chars:
                flush()
                tail = _overlap_tail(current, overlap)
                current = f"{tail}\n\n{piece}".strip() if tail else piece
            else:
                current = candidate
            if len(current) >= max_chars:
                flush()
    flush()
    bounded: list[TextChunk] = []
    for chunk in chunks:
        for part in _split_long_paragraph(chunk.content, max_chars, overlap):
            start = text.find(part[:80], chunk.start_char)
            if start < 0:
                start = chunk.start_char
            bounded.append(TextChunk(part, len(bounded), chunk.section, start, start + len(part)))
    return bounded
