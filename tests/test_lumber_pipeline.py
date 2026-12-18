from __future__ import annotations

import pytest

from lumberjack import Document, Lumberjack
from lumberjack._internal.pipeline import PipelineOptions, build_pipeline
from lumberjack.finalizer import ChunkFinalizer
from lumberjack.models import ChunkDraft, DocTree, Entry, SectionNode
from lumberjack.normalizer import TextNormalizer
from lumberjack.parser import MarkdownParser
from lumberjack.tokenizer import ApproxByteTokenizer
from lumberjack.transformer import PlainTextTransformer, TextTransformer


def test_tree_log_draft_chunk_pipeline_is_explicit() -> None:
    source_document = Document("# Guide\n\nBody", format="markdown")
    document = MarkdownParser().parse(source_document)
    drafts = Lumberjack().splitter.split(document)
    chunks = ChunkFinalizer(ApproxByteTokenizer()).finalize(document, drafts)

    assert isinstance(document, DocTree)
    assert drafts and isinstance(drafts[0], ChunkDraft)
    assert chunks and chunks[0].body == "Body"


def test_pipeline_clears_tokenizer_cache_per_document() -> None:
    """Every run starts from a zero text cache, matching the web/CLI paths."""

    class CacheSpyTokenizer(ApproxByteTokenizer):
        def __init__(self) -> None:
            self.clear_calls = 0

        def clear_cache(self) -> None:
            self.clear_calls += 1

    tokenizer = CacheSpyTokenizer()
    pipeline = build_pipeline(
        PipelineOptions(splitter="incremental-section", max_tokens=50),
        tokenizer=tokenizer,
    )

    pipeline.run(Document("# One\n\nbody one", format="markdown"))
    pipeline.run(Document("# Two\n\nbody two", format="markdown"))

    assert tokenizer.clear_calls == 2


def test_normalizer_and_transformer_are_lossless_for_markup() -> None:
    text = "\ufeff# Title\r\n\r\n**bold**  \r\n\x00"
    seasoned = TextNormalizer().normalize(text)
    planed = TextTransformer().transform(seasoned)

    assert planed == "# Title\n\n**bold**  "


def test_transformer_preserves_markdown_hard_breaks_and_code_whitespace() -> None:
    text = "First line  \nSecond line\n\n```text\nvalue  \n```"

    assert TextTransformer().transform(text) == text


def test_plain_text_transformer_is_explicit_and_preserves_readable_content() -> None:
    text = (
        "# Title\n\nA **bold** and *soft* [link](https://example.com). "
        "Keep snake_case.\n\n```py\nprint('x')\n```"
    )

    assert TextTransformer().transform(text) == text
    assert PlainTextTransformer().transform(text) == (
        "Title\n\nA bold and soft link. Keep snake_case.\n\nprint('x')"
    )


def test_lumberjack_calls_custom_stages_in_order() -> None:
    calls: list[str] = []
    doc_tree = DocTree(title="T", source="", root=SectionNode(level=0, title="T"))
    draft = ChunkDraft(
        entries=[Entry(headings=(), body=" body ", start_line=1, end_line=1)],
        headings=(),
        own_heading=None,
        headings_token_count=0,
        body_token_count=2,
        token_count=2,
    )

    class Parser:
        block_kinds = frozenset({"paragraph"})

        def parse(self, document: Document) -> DocTree:
            del document
            calls.append("parse")
            return doc_tree

    class Splitter:
        tokenizer = ApproxByteTokenizer()

        def split(self, document: DocTree) -> list[ChunkDraft]:
            assert document.title == "T"
            calls.append("split")
            return [draft]

    class TextNormalizer:
        def normalize(self, text: str) -> str:
            calls.append("normalize")
            return text.strip()

    class TextTransformer:
        def transform(self, text: str) -> str:
            calls.append("transform")
            return text.upper()

    jack = Lumberjack(
        parser=Parser(),
        splitter=Splitter(),
        normalizer=TextNormalizer(),
        transformer=TextTransformer(),
    )

    result = jack.saw(Document("ignored"))

    assert calls == ["parse", "split", "normalize", "transform"]
    assert result.document is doc_tree
    assert result.chunks[0].body == "BODY"


def test_lumberjack_rejects_a_splitter_using_a_different_tokenizer() -> None:
    splitter = Lumberjack().splitter

    with pytest.raises(ValueError, match="must share the same tokenizer"):
        Lumberjack(tokenizer=ApproxByteTokenizer(), splitter=splitter)


def test_run_and_trace_preserve_extraction_order_and_input_identity() -> None:
    calls: list[str] = []
    original = Document("text", format="text", source_path="guide.txt")

    class Parser:
        block_kinds = frozenset({"paragraph"})

        def extract(self, document: Document) -> None:
            assert document is original
            calls.append("extract")

        def parse(self, document: Document) -> DocTree:
            assert document is original
            calls.append("parse")
            return MarkdownParser().parse(document)

    jack = Lumberjack(parser=Parser())
    result = jack.saw(original, format="html")
    trace = jack.trace(original, document_title="ignored")
    assert calls == ["extract", "parse", "extract", "parse"]
    assert trace.input is original
    assert result.chunks == list(trace.chunks)
    assert result.document == trace.document
