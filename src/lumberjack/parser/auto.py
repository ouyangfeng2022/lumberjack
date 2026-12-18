"""Public document parsers and automatic format selection."""

from __future__ import annotations

import re
from collections.abc import Callable
from functools import partial
from io import BytesIO
from pathlib import Path
from typing import Literal, get_args
from zipfile import BadZipFile, ZipFile

from .._internal.formats import (
    BINARY_FORMATS,
    SUPPORTED_FORMATS,
    CodeLanguage,
    DetectedFormat,
    InputFormat,
    format_from_suffix,
)
from ..models import DocTree, Document
from ..protocols import ParserProtocol
from .code import NotebookParser, SourceCodeParser, SQLParser
from .docx import DocxParser
from .email import EmlParser, MboxParser, MsgParser
from .epub import EpubParser
from .html import HTMLParser
from .markdown import MarkdownParser
from .pdf import PdfParser
from .presentation import OdpParser, PptParser, PptxParser
from .records import (
    DelimitedTextParser,
    JSONLinesParser,
    JSONParser,
    LogParser,
    TextParser,
    TOMLParser,
    XMLParser,
    YAMLParser,
)
from .sqlite import SQLiteParser
from .xlsx import XlsxParser

# Construct only the selected parser, with fresh state for each document.
_PARSER_FACTORIES: dict[DetectedFormat, Callable[[], ParserProtocol]] = {
    "markdown": MarkdownParser,
    "html": HTMLParser,
    "docx": DocxParser,
    "pdf": PdfParser,
    "epub": EpubParser,
    "pptx": PptxParser,
    "ppt": PptParser,
    "odp": OdpParser,
    "eml": EmlParser,
    "msg": MsgParser,
    "mbox": MboxParser,
    "text": TextParser,
    "log": LogParser,
    "csv": partial(DelimitedTextParser, delimiter=","),
    "tsv": partial(DelimitedTextParser, delimiter="\t"),
    "json": JSONParser,
    "jsonl": JSONLinesParser,
    "xml": XMLParser,
    "yaml": YAMLParser,
    "xlsx": XlsxParser,
    "toml": TOMLParser,
    "sqlite": SQLiteParser,
    "sql": SQLParser,
    **{
        language: partial(SourceCodeParser, language=language)
        for language in get_args(CodeLanguage)
    },
    "notebook": NotebookParser,
}

_HTML_START_RE = re.compile(
    r"^\s*(?:<!doctype\s+html\b|<(?:html|head|body|main|article|section|div|"
    r"h[1-6]|p|table|ul|ol|blockquote|pre)\b)",
    re.IGNORECASE,
)


def _zip_format(data: bytes) -> Literal["docx", "epub", "pptx", "odp"] | None:
    if not data.startswith(b"PK"):
        return None
    try:
        with ZipFile(BytesIO(data)) as archive:
            names = frozenset(archive.namelist())
            if "mimetype" in names:
                mimetype = archive.read("mimetype")
                if mimetype == b"application/epub+zip":
                    return "epub"
                if mimetype == b"application/vnd.oasis.opendocument.presentation":
                    return "odp"
    except BadZipFile:
        return None
    if "[Content_Types].xml" in names and "word/document.xml" in names:
        return "docx"
    if "[Content_Types].xml" in names and "ppt/presentation.xml" in names:
        return "pptx"
    return None


class AutoParser:
    """Select a built-in parser from document provenance or content."""

    block_kinds = frozenset()

    def parse(
        self,
        document: Document | str | bytes | Path,
        *,
        format: InputFormat = "auto",
        document_title: str | None = None,
        metadata_overrides: dict[str, object] | None = None,
        source_path: str | Path | None = None,
    ) -> DocTree:
        if not isinstance(document, Document):
            document = Document(
                source=document,
                format=format,
                document_title=document_title,
                metadata_overrides=dict(metadata_overrides or {}),
                source_path=source_path,
            )
        source = document.source
        if document.format not in SUPPORTED_FORMATS:
            raise ValueError(f"Unsupported input format: {document.format}")

        path = source if isinstance(source, Path) else document.source_path
        data = source.read_bytes() if isinstance(source, Path) else source
        detected = self._detect_format(data, path, document.format)
        if detected in BINARY_FORMATS:
            if isinstance(data, str):
                label = "SQLite" if detected == "sqlite" else detected.upper()
                raise TypeError(f"{label} input must be bytes or a pathlib.Path")
        elif isinstance(data, bytes):
            try:
                data = data.decode("utf-8-sig")
            except UnicodeDecodeError as exc:
                raise ValueError("Text input bytes must contain valid UTF-8") from exc

        parser = _PARSER_FACTORIES[detected]()
        return parser.parse(
            Document(
                source=data,
                format=detected,
                document_title=document.document_title,
                metadata_overrides=dict(document.metadata_overrides),
                source_path=str(path) if path is not None else None,
            )
        )

    def _detect_format(
        self,
        data: str | bytes,
        source_path: str | Path | None,
        requested_format: InputFormat,
    ) -> DetectedFormat:
        if requested_format != "auto":
            return requested_format
        suffix_format = format_from_suffix(source_path)
        if suffix_format is not None:
            return suffix_format
        if isinstance(data, bytes) and data.startswith(b"%PDF-"):
            return "pdf"
        if isinstance(data, bytes) and (zip_format := _zip_format(data)):
            return zip_format
        if isinstance(data, bytes):
            try:
                text = data.decode("utf-8-sig")
            except UnicodeDecodeError as exc:
                raise ValueError(
                    "Unable to infer format from non-DOCX binary input"
                ) from exc
        else:
            text = data
        return "html" if _HTML_START_RE.match(text) else "markdown"


__all__ = ["AutoParser", "InputFormat"]
