"""Private pipeline assembly shared by Python, CLI, and Web interfaces."""

from __future__ import annotations

from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from threading import Lock

from ..block import BlockOption
from ..finalizer import ChunkFinalizer
from ..models import (
    ChunkDraft,
    Document,
    ExtractionResult,
    InputFormat,
    PipelineTrace,
    SplitResult,
)
from ..normalizer import TextNormalizer
from ..parser import AutoParser
from ..protocols import (
    ExtractionParserProtocol,
    ParserProtocol,
    SplitterProtocol,
    TextNormalizerProtocol,
    TextTransformerProtocol,
    TokenizerProtocol,
)
from ..splitter import (
    ExactSectionSplitter,
    ExactSiblingSplitter,
    ExactSubtreeSplitter,
    RecordSplitter,
    SectionSplitter,
    SiblingSplitter,
    SubtreeSplitter,
)
from ..tokenizer import (
    ApproxByteTokenizer,
    TiktokenTokenizer,
    TransformersTokenizer,
)
from ..transformer import TextTransformer
from .trace import TraceStage, select_trace_stages

_SPLITTERS = {
    "sibling": SiblingSplitter,
    "incremental-sibling": SiblingSplitter,
    "exact-sibling": ExactSiblingSplitter,
    "subtree": SubtreeSplitter,
    "incremental-subtree": SubtreeSplitter,
    "exact-subtree": ExactSubtreeSplitter,
    "section": SectionSplitter,
    "incremental-section": SectionSplitter,
    "exact-section": ExactSectionSplitter,
    "record": RecordSplitter,
}

_TOKENIZERS = {
    "approx": ApproxByteTokenizer,
    "tiktoken": TiktokenTokenizer,
    "transformers": TransformersTokenizer,
}
BUILTIN_SPLITTER_NAMES = tuple(_SPLITTERS)
BUILTIN_TOKENIZER_NAMES = tuple(_TOKENIZERS)
DEFAULT_TRACE_MAX_BYTES = 1_048_576


@dataclass(frozen=True, slots=True, kw_only=True)
class PipelineOptions:
    """Built-in selections and tuning shared by all entry points."""

    max_tokens: int = 1200
    splitter: str = "section"
    tokenizer: str = "approx"
    ideal_max_tokens_ratio: float = 0.8
    merge_below_ratio: float = 0.125
    skip_empty_sections: bool = True
    heading_sensitive: bool = True
    max_heading_level: int | None = None
    block_options: tuple[BlockOption, ...] | None = None


DEFAULT_OPTIONS = PipelineOptions()


def _tokenizer_class(
    name: str,
) -> type[ApproxByteTokenizer | TiktokenTokenizer | TransformersTokenizer]:
    factory = _TOKENIZERS.get(name.strip().lower())
    if factory is None:
        raise ValueError(f"Unsupported tokenizer: {name}")
    return factory


class TokenizerRegistry:
    """Reuse expensive tokenizer backends while keeping text caches isolated."""

    def __init__(self) -> None:
        self._templates: dict[type, TiktokenTokenizer | TransformersTokenizer] = {}
        self._lock = Lock()

    def create(self, name: str) -> TokenizerProtocol:
        factory = _tokenizer_class(name)
        if issubclass(factory, ApproxByteTokenizer):
            return ApproxByteTokenizer()
        with self._lock:
            template = self._templates.get(factory)
            if template is None:
                template = factory()
                self._templates[factory] = template
        return template.with_fresh_cache()


@dataclass(slots=True)
class Pipeline:
    """Resolved components for one reusable document pipeline."""

    tokenizer: TokenizerProtocol
    parser: ParserProtocol
    splitter: SplitterProtocol
    finalizer: ChunkFinalizer

    def run(self, document: Document) -> SplitResult:
        result, _, _ = self._run_stages(document)
        return result

    def run_with_trace(self, document: Document) -> tuple[SplitResult, PipelineTrace]:
        """Retain the public intermediate representations only for a trace."""
        result, extraction, drafts = self._run_stages(document)
        return result, PipelineTrace(
            input=document,
            extraction=extraction,
            document=result.document,
            drafts=tuple(drafts),
            chunks=tuple(result.chunks),
        )

    def _run_stages(
        self, document: Document
    ) -> tuple[SplitResult, ExtractionResult | None, list[ChunkDraft]]:
        """Keep hook order identical with and without tracing."""
        # Every document splits from a zero text cache, matching the web path
        # (per-request fresh cache) and the CLI (per-file pipeline).  Optional
        # guard: custom tokenizers may not expose a clearable cache.
        clear_cache = getattr(self.tokenizer, "clear_cache", None)
        if callable(clear_cache):
            clear_cache()
        extraction = (
            self.parser.extract(document)
            if isinstance(self.parser, ExtractionParserProtocol)
            else None
        )
        doc_tree = self.parser.parse(document)
        drafts = self.splitter.split(doc_tree)
        chunks = self.finalizer.finalize(doc_tree, drafts)
        return SplitResult(document=doc_tree, chunks=chunks), extraction, drafts


def build_pipeline(
    options: PipelineOptions = DEFAULT_OPTIONS,
    *,
    tokenizer: TokenizerProtocol | str | None = None,
    parser: ParserProtocol | None = None,
    splitter: SplitterProtocol | str | None = None,
    normalizer: TextNormalizerProtocol | None = None,
    transformer: TextTransformerProtocol | None = None,
) -> Pipeline:
    """Assemble the named components, honoring explicit component injection."""
    if splitter is None:
        splitter = options.splitter
    if tokenizer is None:
        tokenizer = (
            options.tokenizer if isinstance(splitter, str) else splitter.tokenizer
        )
    if isinstance(tokenizer, str):
        tokenizer = _tokenizer_class(tokenizer)()

    if isinstance(splitter, str):
        splitter_class = _SPLITTERS.get(splitter.strip().lower())
        if splitter_class is None:
            raise ValueError(f"Unsupported splitter: {splitter}")
        if splitter_class is RecordSplitter:
            splitter = RecordSplitter(
                tokenizer,
                max_tokens=options.max_tokens,
                ideal_max_tokens_ratio=options.ideal_max_tokens_ratio,
                skip_empty_sections=options.skip_empty_sections,
                block_options=options.block_options,
            )
        else:
            splitter = splitter_class(
                tokenizer,
                max_tokens=options.max_tokens,
                ideal_max_tokens_ratio=options.ideal_max_tokens_ratio,
                merge_below_ratio=options.merge_below_ratio,
                skip_empty_sections=options.skip_empty_sections,
                heading_sensitive=options.heading_sensitive,
                max_heading_level=options.max_heading_level,
                block_options=options.block_options,
            )
    elif splitter.tokenizer is not tokenizer:
        raise ValueError(
            "splitter and finalizer must share the same tokenizer instance"
        )

    return Pipeline(
        tokenizer=tokenizer,
        parser=parser if parser is not None else AutoParser(),
        splitter=splitter,
        finalizer=ChunkFinalizer(
            tokenizer,
            normalizer=normalizer if normalizer is not None else TextNormalizer(),
            transformer=transformer if transformer is not None else TextTransformer(),
            skip_empty_sections=options.skip_empty_sections,
        ),
    )


def execute_pipeline(
    document: Document,
    options: PipelineOptions,
    *,
    tokenizer: TokenizerProtocol | None = None,
    trace_stages: Sequence[TraceStage] = (),
    trace_max_bytes: int = DEFAULT_TRACE_MAX_BYTES,
) -> tuple[SplitResult, dict[str, object] | None]:
    """Run once and serialize only the requested diagnostic stages."""
    pipeline = build_pipeline(options, tokenizer=tokenizer)
    if not trace_stages:
        return pipeline.run(document), None
    result, trace = pipeline.run_with_trace(document)
    return result, select_trace_stages(trace, trace_stages, max_bytes=trace_max_bytes)


def split_source(
    source: str | bytes | Path,
    *,
    format: InputFormat = "auto",
    document_title: str | None = None,
    metadata_overrides: Mapping[str, object] | None = None,
    source_path: str | Path | None = None,
    tokenizer: TokenizerProtocol | str = "approx",
    splitter: SplitterProtocol | str = "section",
    max_tokens: int = 1200,
    ideal_max_tokens_ratio: float = 0.8,
    merge_below_ratio: float = 0.125,
    skip_empty_sections: bool = True,
    heading_sensitive: bool = True,
    max_heading_level: int | None = None,
    block_options: Iterable[BlockOption] | None = None,
) -> SplitResult:
    """Run the configurable built-in pipeline for non-Python interfaces."""
    pipeline = build_pipeline(
        PipelineOptions(
            max_tokens=max_tokens,
            ideal_max_tokens_ratio=ideal_max_tokens_ratio,
            merge_below_ratio=merge_below_ratio,
            skip_empty_sections=skip_empty_sections,
            heading_sensitive=heading_sensitive,
            max_heading_level=max_heading_level,
            block_options=tuple(block_options) if block_options is not None else None,
        ),
        tokenizer=tokenizer,
        splitter=splitter,
    )
    return pipeline.run(
        Document(
            source=source,
            format=format,
            document_title=document_title,
            metadata_overrides=dict(metadata_overrides or {}),
            source_path=source_path,
        )
    )


def trace_source(
    source: str | bytes | Path,
    *,
    format: InputFormat = "auto",
    document_title: str | None = None,
    metadata_overrides: Mapping[str, object] | None = None,
    source_path: str | Path | None = None,
    tokenizer: TokenizerProtocol | str = "approx",
    splitter: SplitterProtocol | str = "section",
    max_tokens: int = 1200,
    ideal_max_tokens_ratio: float = 0.8,
    merge_below_ratio: float = 0.125,
    skip_empty_sections: bool = True,
    heading_sensitive: bool = True,
    max_heading_level: int | None = None,
    block_options: Iterable[BlockOption] | None = None,
) -> PipelineTrace:
    """Run the configurable pipeline and retain public intermediate stages."""
    pipeline = build_pipeline(
        PipelineOptions(
            max_tokens=max_tokens,
            ideal_max_tokens_ratio=ideal_max_tokens_ratio,
            merge_below_ratio=merge_below_ratio,
            skip_empty_sections=skip_empty_sections,
            heading_sensitive=heading_sensitive,
            max_heading_level=max_heading_level,
            block_options=tuple(block_options) if block_options is not None else None,
        ),
        tokenizer=tokenizer,
        splitter=splitter,
    )
    _, trace = pipeline.run_with_trace(
        Document(
            source=source,
            format=format,
            document_title=document_title,
            metadata_overrides=dict(metadata_overrides or {}),
            source_path=source_path,
        )
    )
    return trace


__all__ = [
    "BUILTIN_SPLITTER_NAMES",
    "BUILTIN_TOKENIZER_NAMES",
    "DEFAULT_OPTIONS",
    "DEFAULT_TRACE_MAX_BYTES",
    "Pipeline",
    "PipelineOptions",
    "TokenizerRegistry",
    "build_pipeline",
    "execute_pipeline",
    "split_source",
    "trace_source",
]
