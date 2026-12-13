import os
import re
from pathlib import Path
from typing import List

from app.config import CHUNK_OVERLAP, MAX_CHUNK_SIZE

try:
    import pymupdf
except ImportError:  # pragma: no cover
    pymupdf = None


def extract_pdf_pages(file_path: str) -> list[dict]:
    """Extract text page-by-page from a PDF, rejoining hyphenated words and normalizing paragraph boundaries."""
    if pymupdf is None:
        raise RuntimeError("PyMuPDF is not installed. Install requirements to parse PDF files.")

    pages = []
    with pymupdf.open(file_path) as document:
        for page_number, page in enumerate(document, start=1):
            raw = page.get_text("text") or ""
            # Rejoin hyphenated line wraps (e.g. 'archi-\ntecture' -> 'architecture')
            cleaned = re.sub(r"(\w+)-\n(\w+)", r"\1\2", raw)
            # Normalize soft line breaks inside sentences while keeping paragraph breaks
            cleaned = re.sub(r"(?<!\n)\n(?!\n)", " ", cleaned)
            pages.append({"page_number": page_number, "text": cleaned.strip()})
    return pages


def extract_text_from_pdf(file_path: str) -> str:
    pages = extract_pdf_pages(file_path)
    return "\n\n".join(p["text"] for p in pages)


def extract_pdf_images(file_path: str) -> list[dict]:
    if pymupdf is None:
        raise RuntimeError("PyMuPDF is not installed. Install requirements to parse PDF files.")

    images = []
    with pymupdf.open(file_path) as document:
        for page_number, page in enumerate(document, start=1):
            for image_index, image_info in enumerate(page.get_images(full=True)):
                xref = image_info[0]
                extracted = document.extract_image(xref)
                images.append(
                    {
                        "page_number": page_number,
                        "image_index": image_index,
                        "image_name": f"image_{xref}.{extracted['ext']}",
                        "data": extracted["image"],
                    }
                )
    return images


def chunk_text(
    text: str, chunk_size: int = MAX_CHUNK_SIZE, overlap: int = CHUNK_OVERLAP
) -> List[str]:
    return [
        chunk["content"]
        for chunk in chunk_text_with_locations(text, chunk_size, overlap)
    ]


def chunk_text_with_locations(
    text: str, chunk_size: int = MAX_CHUNK_SIZE, overlap: int = CHUNK_OVERLAP
) -> list[dict]:
    if chunk_size <= 0:
        raise ValueError("chunk_size must be greater than zero.")
    if overlap < 0 or overlap >= chunk_size:
        raise ValueError("overlap must be non-negative and smaller than chunk_size.")

    tokens = list(re.finditer(r"\S+", text))
    if not tokens:
        return []

    normalized_parts = []
    original_positions = []
    for token_index, match in enumerate(tokens):
        if token_index:
            normalized_parts.append(" ")
            original_positions.append(match.start())
        normalized_parts.append(match.group())
        original_positions.extend(range(match.start(), match.end()))

    normalized = "".join(normalized_parts)
    chunks = []
    start = 0
    while start < len(normalized):
        end = min(len(normalized), start + chunk_size)
        content = normalized[start:end]
        content_start = start + len(content) - len(content.lstrip())
        content_end = start + len(content.rstrip()) - 1
        if content_start > content_end:
            content_start, content_end = start, end - 1
        original_start = original_positions[content_start]
        original_end = original_positions[content_end]
        chunks.append(
            {
                "content": content,
                "line_start": text.count("\n", 0, original_start) + 1,
                "line_end": text.count("\n", 0, original_end) + 1,
            }
        )
        if end >= len(normalized):
            break
        start = end - overlap
    return chunks


def chunk_text_sentence_aware(
    text: str,
    chunk_size: int = MAX_CHUNK_SIZE,
    overlap: int = CHUNK_OVERLAP,
    page_number: int | None = None,
) -> list[dict]:
    """Chunk text respecting sentence boundaries, paragraph structures, and metadata."""
    if not text or not text.strip():
        return []
    if chunk_size <= 0:
        raise ValueError("chunk_size must be greater than zero.")
    if overlap < 0 or overlap >= chunk_size:
        raise ValueError("overlap must be non-negative and smaller than chunk_size.")

    # Split into atomic sentences and list elements
    sentence_matches = list(
        re.finditer(
            r"(?:(?<=[.!?])\s+(?=[A-Z0-9`\-\*]))|(?:\n\s*[-*•]\s*)|(?:\n\s*#+\s*)|\n\n+",
            text,
        )
    )

    sentences = []
    last_idx = 0
    for match in sentence_matches:
        raw_part = text[last_idx:match.start()]
        part = raw_part.strip()
        if part:
            s_start = last_idx + len(raw_part) - len(raw_part.lstrip())
            s_end = last_idx + len(raw_part.rstrip())
            sentences.append((part, s_start, max(s_start, s_end - 1)))
        last_idx = match.end()
    raw_trailing = text[last_idx:]
    trailing = raw_trailing.strip()
    if trailing:
        t_start = last_idx + len(raw_trailing) - len(raw_trailing.lstrip())
        t_end = last_idx + len(raw_trailing.rstrip())
        sentences.append((trailing, t_start, max(t_start, t_end - 1)))

    if not sentences:
        # Fall back to character/token chunking if no clear sentence delimiter found
        fallback_chunks = chunk_text_with_locations(text, chunk_size, overlap)
        for c in fallback_chunks:
            c["page_number"] = page_number
        return fallback_chunks

    chunks = []
    current_sentences = []
    current_char_count = 0

    for sent_text, sent_start, sent_end in sentences:
        candidate_len = current_char_count + len(sent_text) + (1 if current_sentences else 0)

        # If adding this sentence exceeds chunk_size and we already have sentences in chunk:
        if candidate_len > chunk_size and current_sentences:
            chunk_content = " ".join(s[0] for s in current_sentences)
            c_start = current_sentences[0][1]
            c_end = current_sentences[-1][2]
            chunks.append({
                "content": chunk_content,
                "line_start": text.count("\n", 0, c_start) + 1,
                "line_end": text.count("\n", 0, c_end) + 1,
                "page_number": page_number,
            })

            # Calculate overlap sentences
            overlap_sentences = []
            overlap_chars = 0
            for prev_s in reversed(current_sentences):
                if overlap_chars + len(prev_s[0]) <= overlap:
                    overlap_sentences.insert(0, prev_s)
                    overlap_chars += len(prev_s[0]) + 1
                else:
                    break
            current_sentences = list(overlap_sentences)
            current_char_count = sum(len(s[0]) for s in current_sentences) + max(0, len(current_sentences) - 1)

        current_sentences.append((sent_text, sent_start, sent_end))
        current_char_count += len(sent_text) + (1 if len(current_sentences) > 1 else 0)

    if current_sentences:
        chunk_content = " ".join(s[0] for s in current_sentences)
        c_start = current_sentences[0][1]
        c_end = current_sentences[-1][2]
        chunks.append({
            "content": chunk_content,
            "line_start": text.count("\n", 0, c_start) + 1,
            "line_end": text.count("\n", 0, c_end) + 1,
            "page_number": page_number,
        })

    return chunks


def save_uploaded_file(uploaded_file, destination_dir: Path) -> str:
    destination_dir.mkdir(parents=True, exist_ok=True)
    destination_path = destination_dir / uploaded_file.filename
    with open(destination_path, "wb") as f:
        f.write(uploaded_file.file.read())
    return str(destination_path)


def read_document_text(file_path: str) -> str:
    suffix = Path(file_path).suffix.lower()
    if suffix == ".pdf":
        return extract_text_from_pdf(file_path)
    with open(file_path, "r", encoding="utf-8") as f:
        return f.read()
