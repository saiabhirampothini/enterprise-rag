"""UTF-8 plain text parser."""

from pathlib import Path

from enterprise_rag.application.errors import PermanentIngestionFailure
from enterprise_rag.application.processing_pipeline import ParsedDocument, TextSegment


class PlainTextDocumentParser:
    def parse(self, path: Path) -> ParsedDocument:
        try:
            text = path.read_text(encoding="utf-8-sig")
        except (OSError, UnicodeError) as exc:
            raise PermanentIngestionFailure("malformed_text") from exc
        return ParsedDocument((TextSegment(text),), {"format": "text"})
