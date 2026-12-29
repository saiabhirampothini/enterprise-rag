"""PDF parser retaining source page numbers."""

from pathlib import Path

from pypdf import PdfReader

from enterprise_rag.application.errors import PermanentIngestionFailure
from enterprise_rag.application.processing_pipeline import ParsedDocument, TextSegment


class PdfDocumentParser:
    def parse(self, path: Path) -> ParsedDocument:
        try:
            reader = PdfReader(path, strict=True)
            if reader.is_encrypted:
                raise PermanentIngestionFailure("encrypted_pdf")
            segments = tuple(
                TextSegment(page.extract_text() or "", {"page_number": page_index})
                for page_index, page in enumerate(reader.pages, start=1)
            )
            return ParsedDocument(segments, {"format": "pdf", "page_count": len(reader.pages)})
        except PermanentIngestionFailure:
            raise
        except Exception as exc:
            raise PermanentIngestionFailure("malformed_pdf") from exc
