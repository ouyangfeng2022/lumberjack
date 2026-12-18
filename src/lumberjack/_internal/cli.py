"""Shared argument adapters for lumber and python -m lumberjack.splitter."""

from __future__ import annotations

import argparse

from ..block import BlockOption
from .pipeline import DEFAULT_OPTIONS, PipelineOptions


def add_budget_arguments(
    split_options: argparse._ArgumentGroup,
    *,
    tuning_options: argparse._ArgumentGroup | None = None,
) -> None:
    split_options.add_argument(
        "--max-tokens",
        type=int,
        default=DEFAULT_OPTIONS.max_tokens,
        help="Maximum tokens per chunk",
    )

    if tuning_options is None:
        tuning_options = split_options
    tuning_options.add_argument(
        "--ideal-max-tokens-ratio",
        type=float,
        default=DEFAULT_OPTIONS.ideal_max_tokens_ratio,
        help="Preferred split budget as a ratio of --max-tokens",
    )
    tuning_options.add_argument(
        "--merge-below-ratio",
        type=float,
        default=DEFAULT_OPTIONS.merge_below_ratio,
        help="Tail-fragment merge threshold as a fraction of --max-tokens "
        "in [0.0, 1.0); 0 disables merging (default: 0.125)",
    )
    tuning_options.add_argument(
        "--heading-sensitive",
        action=argparse.BooleanOptionalAction,
        default=DEFAULT_OPTIONS.heading_sensitive,
        help="Include the chunk's external heading-path tokens in split budgets "
        "(default: enabled). Headings are always returned as metadata.",
    )
    tuning_options.add_argument(
        "--max-heading-level",
        type=int,
        default=DEFAULT_OPTIONS.max_heading_level,
        help="Maximum heading level to keep as chunk section context. "
        "Deeper headings are rendered as body text.",
    )


def options_from_args(
    args: argparse.Namespace, *, block_options: tuple[BlockOption, ...] | None = None
) -> PipelineOptions:
    return PipelineOptions(
        tokenizer=args.tokenizer,
        splitter=args.splitter,
        max_tokens=args.max_tokens,
        ideal_max_tokens_ratio=args.ideal_max_tokens_ratio,
        merge_below_ratio=args.merge_below_ratio,
        heading_sensitive=args.heading_sensitive,
        max_heading_level=args.max_heading_level,
        block_options=block_options,
    )
