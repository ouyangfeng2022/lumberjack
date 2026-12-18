"""Runnable splitter entry: split one file and inspect the resulting chunks.

Usage::

    python -m lumberjack.splitter FILE [--splitter NAME] [--max-tokens N] ...

Reads ``-`` as UTF-8 text from stdin. Runs the built-in parse-split-finalize
pipeline and prints the same chunk-result JSON envelope as the ``lumber`` CLI,
so the two outputs can be diffed directly. Batching, output files, and trace
stages stay in ``lumber``; this entry focuses on interactive split inspection.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import cast

from .._internal.cli import add_budget_arguments, options_from_args
from .._internal.formats import SUPPORTED_FORMATS
from .._internal.pipeline import (
    BUILTIN_SPLITTER_NAMES,
    BUILTIN_TOKENIZER_NAMES,
    DEFAULT_OPTIONS,
    execute_pipeline,
)
from ..models import Document, InputFormat
from ..serialization import split_result_to_dict


def build_parser() -> argparse.ArgumentParser:
    """Build the ``python -m lumberjack.splitter`` argument parser."""
    parser = argparse.ArgumentParser(
        prog="python -m lumberjack.splitter",
        description="Split one document and print the chunk result as JSON",
    )
    parser.add_argument("input", help="Document file path, or - to read stdin text")
    parser.add_argument(
        "--format",
        choices=sorted(SUPPORTED_FORMATS),
        default="auto",
        metavar="FORMAT",
        help="Input format (default: auto-detect from extension and content)",
    )
    split_options = parser.add_argument_group("splitting")
    split_options.add_argument(
        "--splitter",
        choices=BUILTIN_SPLITTER_NAMES,
        default=DEFAULT_OPTIONS.splitter,
        metavar="NAME",
        help=(
            "Splitter implementation. 'sibling'/'subtree'/'section' default "
            "to incremental counting; 'exact-*' selects full recounting. "
            "Use 'record' for CSV/TSV, JSONL, and log files."
        ),
    )
    split_options.add_argument(
        "--tokenizer",
        choices=BUILTIN_TOKENIZER_NAMES,
        default=DEFAULT_OPTIONS.tokenizer,
        metavar="ENGINE",
        help="Tokenizer engine used to encode and count text (default: approx)",
    )
    add_budget_arguments(split_options)
    return parser


def _read_source(value: str) -> str | Path:
    if value == "-":
        return sys.stdin.read()
    path = Path(value)
    if not path.is_file():
        raise SystemExit(f"error: no such file: {path}")
    return path


def main() -> None:
    """Entry point: split one document and print the chunk result."""
    args = build_parser().parse_args()
    source = _read_source(args.input)
    result, _ = execute_pipeline(
        Document(source, format=cast(InputFormat, args.format)), options_from_args(args)
    )
    print(json.dumps(split_result_to_dict(result), ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
