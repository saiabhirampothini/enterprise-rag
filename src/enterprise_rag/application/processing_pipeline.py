"""Testable text preprocessing and character chunking strategies."""

import re
import unicodedata
from dataclasses import dataclass, field
from pathlib import Path
from typing import Protocol

from enterprise_rag.application.errors import PermanentIngestionFailure


@dataclass(frozen=True)
class TextSegment:
    text: str
    source_metadata: dict[str, str | int | None] = field(default_factory=dict)


@dataclass(frozen=True)
class ParsedDocument:
    segments: tuple[TextSegment, ...]
    source_metadata: dict[str, str | int | None] = field(default_factory=dict)


class DocumentParser(Protocol):
    def parse(self, path: Path) -> ParsedDocument: ...


class ParserRegistry:
    """Select parser strategy from persisted MIME type and safe file extension."""

    def __init__(
        self,
        *,
        pdf_parser: DocumentParser,
        docx_parser: DocumentParser,
        text_parser: DocumentParser,
    ) -> None:
        self._parsers = {
            "pdf": pdf_parser,
            "docx": docx_parser,
            "text": text_parser,
        }

    def select(self, *, content_type: str | None, file_name: str | None) -> DocumentParser:
        media_type = (content_type or "").split(";", maxsplit=1)[0].strip().lower()
        extension = Path(file_name or "").suffix.lower()
        if media_type == "application/pdf" or extension == ".pdf":
            return self._parsers["pdf"]
        if (
            media_type == "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
            or extension == ".docx"
        ):
            return self._parsers["docx"]
        if media_type == "text/plain" or extension in {".txt", ".text"}:
            return self._parsers["text"]
        raise PermanentIngestionFailure("unsupported_file_type")


class TextPreprocessor:
    """Normalize Unicode and controls while retaining paragraph boundaries."""

    def process(self, document: ParsedDocument) -> ParsedDocument:
        processed: list[TextSegment] = []
        for segment in document.segments:
            text = unicodedata.normalize("NFC", segment.text.replace("\r\n", "\n"))
            clean = "".join(
                character
                for character in text
                if character in "\n\t" or unicodedata.category(character) != "Cc"
            )
            lines = [re.sub(r"[ \t]+", " ", line).strip() for line in clean.split("\n")]
            clean = re.sub(r"\n{3,}", "\n\n", "\n".join(lines)).strip()
            if clean:
                processed.append(TextSegment(clean, dict(segment.source_metadata)))
        if not processed:
            raise PermanentIngestionFailure("empty_document")
        return ParsedDocument(tuple(processed), dict(document.source_metadata))


@dataclass(frozen=True)
class ChunkDraft:
    chunk_index: int
    text: str
    source_metadata: dict[str, str | int | None]


class Chunker(Protocol):
    def chunk(self, document: ParsedDocument) -> list[ChunkDraft]: ...


class RecursiveCharacterChunker:
    """Split at paragraph, newline, then word boundaries with deterministic overlap."""

    def __init__(self, *, chunk_size: int, overlap: int) -> None:
        if chunk_size < 1:
            raise ValueError("chunk_size must be positive")
        if not 0 <= overlap < chunk_size:
            raise ValueError("overlap must be non-negative and smaller than chunk_size")
        self._chunk_size = chunk_size
        self._overlap = overlap

    def chunk(self, document: ParsedDocument) -> list[ChunkDraft]:
        chunks: list[ChunkDraft] = []
        for segment in document.segments:
            text = segment.text.strip()
            start = 0
            while start < len(text):
                end = min(start + self._chunk_size, len(text))
                if end < len(text):
                    floor = start + max(1, self._chunk_size // 2)
                    for separator in ("\n\n", "\n", " "):
                        candidate = text.rfind(separator, floor, end)
                        if candidate >= floor:
                            end = candidate + len(separator)
                            break
                piece = text[start:end].strip()
                if piece:
                    chunks.append(ChunkDraft(len(chunks), piece, dict(segment.source_metadata)))
                if end >= len(text):
                    break
                start = max(start + 1, end - self._overlap)

        return chunks
