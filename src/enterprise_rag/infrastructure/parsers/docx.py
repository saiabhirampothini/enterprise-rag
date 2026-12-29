"""DOCX parser preserving paragraph headings and table rows."""

from pathlib import Path

from docx import Document as OpenDocument
from docx.oxml.table import CT_Tbl
from docx.oxml.text.paragraph import CT_P
from docx.table import Table
from docx.text.paragraph import Paragraph

from enterprise_rag.application.errors import PermanentIngestionFailure
from enterprise_rag.application.processing_pipeline import ParsedDocument, TextSegment


class DocxDocumentParser:
    def parse(self, path: Path) -> ParsedDocument:
        try:
            document = OpenDocument(path)
            segments: list[TextSegment] = []
            current_heading: str | None = None
            paragraph_index = 0
            table_index = 0
            for block in document.element.body.iterchildren():
                if isinstance(block, CT_P):
                    paragraph = Paragraph(block, document)
                    text = paragraph.text
                    style_name = paragraph.style.name if paragraph.style else "Normal"
                    if style_name.startswith("Heading") and text.strip():
                        current_heading = text.strip()
                    if text.strip():
                        segments.append(
                            TextSegment(
                                text,
                                {
                                    "paragraph_index": paragraph_index,
                                    "heading": current_heading,
                                    "style": style_name,
                                },
                            )
                        )
                    paragraph_index += 1
                elif isinstance(block, CT_Tbl):
                    table = Table(block, document)
                    for row_index, row in enumerate(table.rows):
                        text = " | ".join(cell.text.strip() for cell in row.cells).strip()
                        if text:
                            segments.append(
                                TextSegment(
                                    text,
                                    {
                                        "table_index": table_index,
                                        "row_index": row_index,
                                        "heading": current_heading,
                                    },
                                )
                            )
                    table_index += 1
            return ParsedDocument(tuple(segments), {"format": "docx"})
        except Exception as exc:
            raise PermanentIngestionFailure("malformed_docx") from exc
