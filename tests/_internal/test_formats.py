from pathlib import Path
from typing import get_args
from unittest.mock import Mock

import pytest

from lumberjack._internal.formats import (
    BINARY_FORMATS,
    FORMAT_EXTENSIONS,
    SUPPORTED_FORMATS,
    TEXT_FORMATS,
    CodeLanguage,
    DetectedFormat,
    InputFormat,
    TextFormat,
    detect_format_from_filename,
    format_from_suffix,
    has_known_suffix,
)
from lumberjack.models import InputFormat as ModelInputFormat
from lumberjack.parser import (
    AutoParser,
    EpubParser,
    HTMLParser,
    MarkdownParser,
    PdfParser,
    SourceCodeParser,
)
from lumberjack.parser import InputFormat as ParserInputFormat
from lumberjack.parser.auto import _PARSER_FACTORIES


def test_format_names_match_public_types_and_parser_factories() -> None:
    assert InputFormat is ModelInputFormat is ParserInputFormat
    assert get_args(InputFormat) == ("auto", *get_args(DetectedFormat))
    assert {"auto", *FORMAT_EXTENSIONS} == SUPPORTED_FORMATS
    assert FORMAT_EXTENSIONS.keys() == _PARSER_FACTORIES.keys()
    assert set(get_args(TextFormat)) == TEXT_FORMATS
    assert BINARY_FORMATS.isdisjoint(TEXT_FORMATS)
    assert FORMAT_EXTENSIONS.keys() == BINARY_FORMATS | TEXT_FORMATS


def test_all_extensions_are_unambiguous_and_case_insensitive() -> None:
    for fmt, extensions in FORMAT_EXTENSIONS.items():
        assert extensions
        for extension in extensions:
            name = f"archive.guide.{extension.upper()}"
            assert has_known_suffix(name)
            assert format_from_suffix(Path(name)) == fmt
            assert detect_format_from_filename(name) == fmt
            assert AutoParser()._detect_format("<h1>Title</h1>", name, "auto") == fmt


@pytest.mark.parametrize("filename", ["", "README", ".pdf", "file.unknown"])
def test_unknown_suffix_preserves_each_entry_points_fallback(filename: str) -> None:
    assert not has_known_suffix(filename)
    assert format_from_suffix(filename) is None
    assert detect_format_from_filename(filename) == "markdown"
    parser = AutoParser()
    assert parser._detect_format("<h1>Title</h1>", filename, "auto") == "html"
    assert parser._detect_format(b"%PDF-1.7", filename, "auto") == "pdf"
    assert parser._detect_format("body", filename, "auto") == "markdown"


def test_only_the_selected_parser_is_constructed_per_document(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    factories = {
        name: Mock(wraps=factory) for name, factory in _PARSER_FACTORIES.items()
    }
    for name, factory in factories.items():
        monkeypatch.setitem(_PARSER_FACTORIES, name, factory)

    parser = AutoParser()
    parser.parse("first", format="text")
    parser.parse("second", source_path="second.txt")

    assert factories["text"].call_count == 2
    assert sum(factory.call_count for factory in factories.values()) == 2


def test_code_parser_factories_bind_their_own_language() -> None:
    for language in get_args(CodeLanguage):
        parser = _PARSER_FACTORIES[language]()
        assert isinstance(parser, SourceCodeParser)
        assert parser.language == language


def test_converters_declare_the_same_blocks_as_their_default_parsers() -> None:
    assert PdfParser.block_kinds == MarkdownParser().block_kinds
    assert EpubParser.block_kinds == HTMLParser().block_kinds


def test_explicit_text_format_takes_precedence_and_decodes_utf8_bom() -> None:
    tree = AutoParser().parse(
        b"\xef\xbb\xbf# Guide\n\nBody",
        format="markdown",
        source_path=Path("guide.pdf"),
        metadata_overrides={"author": "Ada"},
    )
    assert tree.title == "Guide"
    assert tree.source_path == "guide.pdf"
    assert tree.metadata["author"] == "Ada"


def test_invalid_utf8_and_unknown_binary_inputs_have_distinct_errors() -> None:
    with pytest.raises(ValueError, match="Text input bytes must contain valid UTF-8"):
        AutoParser().parse(b"\xff", source_path="invalid.md")
    with pytest.raises(ValueError, match="Unable to infer format"):
        AutoParser().parse(b"\xff")


@pytest.mark.parametrize("fmt", sorted(BINARY_FORMATS))
def test_all_binary_formats_reject_text_before_parsing(fmt: DetectedFormat) -> None:
    label = "SQLite" if fmt == "sqlite" else fmt.upper()
    with pytest.raises(
        TypeError, match=f"{label} input must be bytes or a pathlib.Path"
    ):
        AutoParser().parse("text", format=fmt)
