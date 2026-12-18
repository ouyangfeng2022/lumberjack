from __future__ import annotations

import re
import threading
from collections.abc import Callable
from typing import Any, Literal, TypeVar

import anyio
from fastapi import APIRouter, File, Form, HTTPException, Request, UploadFile
from pydantic import BaseModel
from pydantic import Field as PydanticField

from lumberjack._internal.formats import (
    BINARY_FORMATS,
    DetectedFormat,
    InputFormat,
    TextFormat,
    detect_format_from_filename,
)
from lumberjack._internal.options import (
    parse_block_config_json,
    parse_block_config_mapping,
)
from lumberjack._internal.pipeline import (
    DEFAULT_OPTIONS,
    DEFAULT_SPLITTER,
    DEFAULT_TOKENIZER,
    DEFAULT_TRACE_MAX_BYTES,
    PipelineOptions,
    TokenizerRegistry,
    execute_pipeline,
)
from lumberjack._internal.trace import TraceStage
from lumberjack.block import BlockOption
from lumberjack.models import Document, SourceLocation, SplitResult
from lumberjack.serialization import CHUNK_SCHEMA_VERSION, chunk_to_dict

from .gate import SplitExecutionGate
from .limits import ServerLimits, build_commit, package_version

router = APIRouter()
_TOKENIZERS = TokenizerRegistry()

TokenizerName = Literal["approx", "tiktoken", "transformers"]
SplitterName = Literal[
    "sibling",
    "exact-sibling",
    "incremental-sibling",
    "subtree",
    "exact-subtree",
    "incremental-subtree",
    "section",
    "exact-section",
    "incremental-section",
    "record",
]

# Matches multi-segment absolute paths (POSIX and Windows drive letters) so a
# parser or importer error cannot leak the server's filesystem layout.
_PATH_LIKE = re.compile(r"(?:/[A-Za-z0-9_.\-]+){2,}|[A-Za-z]:\\[^\s\"']+")


class TextSplitRequest(BaseModel):
    text: str
    input_format: TextFormat = "markdown"
    max_tokens: int = PydanticField(DEFAULT_OPTIONS.max_tokens, gt=0)
    ideal_max_tokens_ratio: float = PydanticField(
        DEFAULT_OPTIONS.ideal_max_tokens_ratio, gt=0, le=1
    )
    merge_below_ratio: float = PydanticField(
        DEFAULT_OPTIONS.merge_below_ratio, ge=0, lt=1
    )
    skip_empty_sections: bool = DEFAULT_OPTIONS.skip_empty_sections
    heading_sensitive: bool = DEFAULT_OPTIONS.heading_sensitive
    block_configs: dict[str, Any] | None = None
    tokenizer: TokenizerName = PydanticField(
        DEFAULT_TOKENIZER,
        description="Tokenizer engine used only to encode and count text.",
    )
    splitter: SplitterName = PydanticField(
        DEFAULT_SPLITTER,
        description=(
            "Splitter topology and counting mode. Unprefixed names use "
            "incremental measurement; exact-* names fully recount candidates."
        ),
    )
    max_heading_level: int | None = PydanticField(
        DEFAULT_OPTIONS.max_heading_level, ge=0
    )
    trace_stages: list[TraceStage] = PydanticField(default_factory=list)
    trace_max_bytes: int = PydanticField(DEFAULT_TRACE_MAX_BYTES, gt=0, le=10_485_760)


class ChunkResponse(BaseModel):
    chunk_id: str
    chunk_type: str
    body: str
    token_count: int
    estimated_token_count: int
    headings_token_count: int
    body_token_count: int
    ancestor_headings: list[tuple[int, str]]
    own_heading: tuple[int, str] | None
    section_level: int
    document_title: str
    document_path: str | None
    start_line: int | None
    end_line: int | None
    source_locations: list[SourceLocation]
    protected: bool


class SplitResponse(BaseModel):
    schema_version: str
    document: str
    metadata: dict[str, Any]
    reference_definitions: dict[str, dict[str, str]]
    chunk_count: int
    chunks: list[ChunkResponse]
    trace: dict[str, Any] | None = None


_T = TypeVar("_T")


def _sanitize_detail(message: str) -> str:
    """Replace absolute-path substrings so errors do not leak local layout."""
    return _PATH_LIKE.sub("<path>", message)


def _pipeline_http_error(error: Exception) -> HTTPException:
    if isinstance(error, (ImportError, UnicodeDecodeError, ValueError)):
        return HTTPException(status_code=400, detail=_sanitize_detail(str(error)))
    return HTTPException(status_code=500, detail="Internal split pipeline error")


async def _run_split(request: Request, work: Callable[[], _T]) -> _T:
    """Run one split under the concurrency gate and the split timeout.

    The blocking pipeline work is offloaded to a worker thread so a slow or
    oversized document cannot stall the event loop. When the timeout expires
    the request fails with ``503`` even though the abandoned worker thread may
    finish in the background — the worker keeps its concurrency slot until it
    actually finishes, so the configured limit cannot be exhausted by zombie
    threads.
    """
    limits = _limits(request)
    gate: SplitExecutionGate = request.app.state.split_gate
    lease = -1
    thread_started = threading.Event()

    def worker() -> _T:
        thread_started.set()
        try:
            return work()
        finally:
            gate.release(lease)

    try:
        with anyio.move_on_after(limits.split_timeout_seconds):
            lease = await gate.acquire()
            return await anyio.to_thread.run_sync(  # ty: ignore[unresolved-attribute]
                worker, abandon_on_cancel=True
            )
        raise HTTPException(
            status_code=503,
            detail="split exceeded the configured time budget; reduce the input size",
        )
    except BaseException:
        # The worker never started, so its finally-block will not fire; the
        # same lease is released here instead (release is idempotent, so the
        # race with a just-started thread is harmless).
        if lease >= 0 and not thread_started.is_set():
            gate.release(lease)
        raise


def _limits(request: Request) -> ServerLimits:
    limits: ServerLimits = request.app.state.limits
    return limits


def _reject_oversized(request: Request, size_bytes: int) -> None:
    limits = _limits(request)
    if size_bytes > limits.max_body_bytes:
        raise HTTPException(
            status_code=413,
            detail=f"request body exceeds {limits.max_body_bytes} bytes",
        )


def _parse_block_configs(
    raw: dict[str, Any] | str | None,
) -> tuple[BlockOption, ...] | None:
    try:
        options = (
            parse_block_config_json(raw)
            if isinstance(raw, str)
            else parse_block_config_mapping(raw)
        )
        return tuple(options) if options is not None else None
    except (TypeError, ValueError) as error:
        raise HTTPException(
            status_code=400, detail=_sanitize_detail(str(error))
        ) from error


async def _split_response(
    request: Request,
    source: str | bytes,
    input_format: DetectedFormat,
    options: PipelineOptions,
    *,
    filename: str | None = None,
    trace_stages: list[TraceStage],
    trace_max_bytes: int,
) -> SplitResponse:
    """Keep decoding and tokenization inside the worker for both HTTP inputs."""

    def work() -> tuple[SplitResult, dict[str, object] | None]:
        try:
            # Traces expose decoded text for uploads, but retain binary input as bytes.
            content = (
                source.decode("utf-8-sig")
                if isinstance(source, bytes) and input_format not in BINARY_FORMATS
                else source
            )
            return execute_pipeline(
                Document(
                    content,
                    format=input_format,
                    document_title=filename,
                    source_path=filename,
                ),
                options=options,
                tokenizer=_TOKENIZERS.create(options.tokenizer),
                trace_stages=trace_stages,
                trace_max_bytes=trace_max_bytes,
            )
        except Exception as error:
            raise _pipeline_http_error(error) from error

    result, trace = await _run_split(request, work)
    # Preserve FastAPI's metadata encoding, including YAML binary values.
    return SplitResponse(
        schema_version=CHUNK_SCHEMA_VERSION,
        document=result.document.title,
        metadata=result.document.metadata,
        reference_definitions=result.document.reference_definitions,
        chunk_count=len(result.chunks),
        chunks=[ChunkResponse(**chunk_to_dict(chunk)) for chunk in result.chunks],
        trace=trace,
    )


@router.get("/health")
def health() -> dict[str, str]:
    """Liveness probe that also reports the running package version."""
    return {"status": "ok", "version": package_version()}


@router.get("/version")
def version() -> dict[str, str | None]:
    """Deployment version info (package version and optional build commit)."""
    return {"version": package_version(), "commit": build_commit()}


@router.post("/split/text", response_model=SplitResponse)
async def split_text(payload: TextSplitRequest, request: Request) -> SplitResponse:
    """Split Markdown or HTML text from a JSON request body into chunks."""
    _reject_oversized(request, len(payload.text.encode("utf-8")))
    return await _split_response(
        request,
        payload.text,
        payload.input_format,
        PipelineOptions(
            tokenizer=payload.tokenizer,
            splitter=payload.splitter,
            max_tokens=payload.max_tokens,
            ideal_max_tokens_ratio=payload.ideal_max_tokens_ratio,
            merge_below_ratio=payload.merge_below_ratio,
            skip_empty_sections=payload.skip_empty_sections,
            heading_sensitive=payload.heading_sensitive,
            max_heading_level=payload.max_heading_level,
            block_options=_parse_block_configs(payload.block_configs),
        ),
        trace_stages=payload.trace_stages,
        trace_max_bytes=payload.trace_max_bytes,
    )


@router.post("/split/file", response_model=SplitResponse)
async def split_file(
    request: Request,
    file: UploadFile = File(...),  # noqa: B008
    input_format: InputFormat = Form("auto"),  # noqa: B008
    max_tokens: int = Form(DEFAULT_OPTIONS.max_tokens, gt=0),
    ideal_max_tokens_ratio: float = Form(
        DEFAULT_OPTIONS.ideal_max_tokens_ratio, gt=0, le=1
    ),
    merge_below_ratio: float = Form(DEFAULT_OPTIONS.merge_below_ratio, ge=0, lt=1),
    skip_empty_sections: bool = Form(DEFAULT_OPTIONS.skip_empty_sections),
    heading_sensitive: bool = Form(DEFAULT_OPTIONS.heading_sensitive),
    block_configs: str = Form(""),
    tokenizer: TokenizerName = Form(  # noqa: B008
        DEFAULT_TOKENIZER,
        description="Tokenizer engine used only to encode and count text.",
    ),
    splitter: SplitterName = Form(  # noqa: B008
        DEFAULT_SPLITTER,
        description=(
            "Splitter topology and counting mode. Unprefixed names use "
            "incremental measurement; exact-* names fully recount candidates."
        ),
    ),
    max_heading_level: int | None = Form(DEFAULT_OPTIONS.max_heading_level, ge=0),
    trace_stages: list[TraceStage] = Form([]),  # noqa: B008
    trace_max_bytes: int = Form(DEFAULT_TRACE_MAX_BYTES, gt=0, le=10_485_760),
) -> SplitResponse:
    """Split an uploaded supported document file into chunks.

    The input format is auto-detected from the file extension when
    ``input_format`` is ``"auto"``. Set an explicit format to override.
    """
    raw = await file.read()
    _reject_oversized(request, len(raw))
    return await _split_response(
        request,
        raw,
        detect_format_from_filename(file.filename or "", input_format),
        PipelineOptions(
            tokenizer=tokenizer,
            splitter=splitter,
            max_tokens=max_tokens,
            ideal_max_tokens_ratio=ideal_max_tokens_ratio,
            merge_below_ratio=merge_below_ratio,
            skip_empty_sections=skip_empty_sections,
            heading_sensitive=heading_sensitive,
            max_heading_level=max_heading_level,
            block_options=_parse_block_configs(block_configs),
        ),
        filename=file.filename,
        trace_stages=trace_stages,
        trace_max_bytes=trace_max_bytes,
    )
