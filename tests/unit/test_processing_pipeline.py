from pathlib import Path

import pytest
from docx import Document

from enterprise_rag.application.errors import PermanentIngestionFailure
from enterprise_rag.application.processing_pipeline import (
    ParsedDocument,
    ParserRegistry,
    RecursiveCharacterChunker,
    TextPreprocessor,
    TextSegment,
)
from enterprise_rag.infrastructure.parsers.docx import DocxDocumentParser
from enterprise_rag.infrastructure.parsers.pdf import PdfDocumentParser
from enterprise_rag.infrastructure.parsers.text import PlainTextDocumentParser


def test_preprocessor_normalizes_controls_and_preserves_paragraphs() -> None:
    parsed = ParsedDocument(
        (TextSegment("Cafe\u0301\x00   policy\r\n\r\nNext\tparagraph"),),
        {"format": "text"},
    )
    result = TextPreprocessor().process(parsed)
    assert result.segments[0].text == "Café policy\n\nNext paragraph"
    assert result.source_metadata == {"format": "text"}


def test_preprocessor_rejects_empty_content() -> None:
    with pytest.raises(PermanentIngestionFailure, match="empty_document"):
        TextPreprocessor().process(ParsedDocument((TextSegment("\x00  \n"),)))


def test_recursive_chunker_is_deterministic_and_keeps_source_metadata() -> None:
    document = ParsedDocument(
        (TextSegment("alpha beta gamma delta epsilon zeta", {"page_number": 2}),)
    )
    chunker = RecursiveCharacterChunker(chunk_size=16, overlap=5)
    first = chunker.chunk(document)
    second = chunker.chunk(document)
    assert first == second
    assert [chunk.chunk_index for chunk in first] == list(range(len(first)))
    assert all(chunk.source_metadata == {"page_number": 2} for chunk in first)
    assert any(
        set(first[index].text.split()) & set(first[index + 1].text.split())
        for index in range(len(first) - 1)
    )


def test_text_parser_reads_utf8_and_rejects_invalid_encoding(tmp_path: Path) -> None:
    path = tmp_path / "source.txt"
    path.write_text("policy text", encoding="utf-8")
    assert PlainTextDocumentParser().parse(path).segments[0].text == "policy text"
    path.write_bytes(b"\xff\xfe")
    with pytest.raises(PermanentIngestionFailure, match="malformed_text"):
        PlainTextDocumentParser().parse(path)


def test_docx_parser_preserves_heading_and_table_rows(tmp_path: Path) -> None:
    path = tmp_path / "source.docx"
    document = Document()
    document.add_heading("Security policy", level=1)
    document.add_paragraph("Keep records safely.")
    table = document.add_table(rows=1, cols=2)
    table.cell(0, 0).text = "Access"
    table.cell(0, 1).text = "Restricted"
    document.save(path)

    parsed = DocxDocumentParser().parse(path)
    assert [segment.text for segment in parsed.segments] == [
        "Security policy",
        "Keep records safely.",
        "Access | Restricted",
    ]
    assert parsed.segments[1].source_metadata["heading"] == "Security policy"
    assert parsed.segments[2].source_metadata["table_index"] == 0


def test_pdf_parser_preserves_page_numbers(tmp_path: Path) -> None:
    from pypdf import PdfWriter

    path = tmp_path / "source.pdf"
    writer = PdfWriter()
    writer.add_blank_page(width=100, height=100)
    with path.open("wb") as output:
        writer.write(output)
    parsed = PdfDocumentParser().parse(path)
    assert parsed.segments[0].source_metadata == {"page_number": 1}
    assert parsed.source_metadata["page_count"] == 1


def test_malformed_pdf_and_docx_return_stable_parser_failures(tmp_path: Path) -> None:
    path = tmp_path / "broken.bin"
    path.write_bytes(b"not a document")
    with pytest.raises(PermanentIngestionFailure, match="malformed_pdf"):
        PdfDocumentParser().parse(path)
    with pytest.raises(PermanentIngestionFailure, match="malformed_docx"):
        DocxDocumentParser().parse(path)


def test_parser_registry_selects_supported_types_and_rejects_unknown() -> None:
    registry = ParserRegistry(
        pdf_parser=PdfDocumentParser(),
        docx_parser=DocxDocumentParser(),
        text_parser=PlainTextDocumentParser(),
    )
    assert (
        registry.select(content_type="application/pdf", file_name="x.bin").__class__
        is PdfDocumentParser
    )
    assert registry.select(content_type=None, file_name="x.docx").__class__ is DocxDocumentParser
    assert (
        registry.select(content_type="text/plain", file_name="x").__class__
        is PlainTextDocumentParser
    )
    with pytest.raises(PermanentIngestionFailure, match="unsupported_file_type"):
        registry.select(content_type="application/zip", file_name="x.zip")
