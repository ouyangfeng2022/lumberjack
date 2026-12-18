from __future__ import annotations

import pytest

from lumberjack.block import BlockConfig, BlockKind
from lumberjack.models import ChunkDraft, Entry, complete_heading_path
from lumberjack.parser.markdown.parser import MarkdownParser
from lumberjack.splitter import (
    ExactSiblingSplitter as SiblingSplitter,
)
from lumberjack.splitter import (
    ExactSubtreeSplitter as SubtreeSplitter,
)
from lumberjack.splitter import (
    IncrementalSiblingSplitter,
    IncrementalSubtreeSplitter,
)
from lumberjack.splitter.context import IncrementalCountingContext
from lumberjack.tokenizer import ApproxByteTokenizer
from tests.helpers import (
    FIXTURES_DIR,
    BaseParams,
    CharacterTokenizer,
    TableBlockParams,
    create_splitter,
    resolve_block_options,
    saw,
    section_splitter_options,
    splitter_options,
)

FIXTURE = (FIXTURES_DIR / "markdown" / "sample.md").read_text(encoding="utf-8")

MERGED_SECTION_FIXTURE = """# Development Guide

## Current Scope

Scope body.

## Milestones

### M0

M0 body.

### M1

M1 body.

## Suggested Workflow

Workflow body.
"""

SIBLING_SECTION_FIXTURE = """# Alpha

Alpha summary.

# Beta

## Beta One

This subsection stays comfortably under the budget.

## Beta Two

This subsection also stays under the budget by itself.
"""

MULTI_ROOT_FIXTURE = """# First

First body.

# Second

Second body.
"""

GREEDY_SIBLING_FIXTURE = """# Parent

## One

One body.

## Two

Two body.

## Three

Three body is a little longer.
"""

THIRD_LEVEL_FIXTURE = """# Root

## Scope

### A

Alpha body.

### B

Beta body.
"""

LIST_FIXTURE = """- alpha alpha alpha alpha
- beta beta beta beta
- gamma gamma gamma gamma
"""

CODE_FENCE_FIXTURE = """```python
print("alpha")
print("beta")
print("gamma")
```"""

LONG_URL_FIXTURE = "See https://example.com/really/long/path/that/should/not/be/split/in/chunks for details."

HEADING_SPLITTER_FIXTURE = """# Parent

Parent intro.

## One

One body.

## Two

Two body.
"""

HEADING_OVERSIZED_FIXTURE = """# Long

Alpha bravo charlie delta echo foxtrot golf hotel india juliet.
"""


class RecordingTokenizer(CharacterTokenizer):
    """Records every ``count`` argument; drives the incremental split path."""

    def __init__(self) -> None:
        self.counted: list[str] = []

    def count(self, text: str, *, cache: bool = False) -> int:  # noqa: ARG002
        self.counted.append(text)
        return super().count(text)


def markdown_block_options(
    overrides: dict[str, BaseParams] | None = None,
) -> dict[str, BaseParams]:
    return resolve_block_options(MarkdownParser().block_kinds, overrides)


def test_splitter_preserves_heading_context() -> None:
    """Test that splitter preserves heading hierarchy in chunks."""
    document = MarkdownParser().parse(FIXTURE, document_title="sample.md")
    splitter = SiblingSplitter(
        tokenizer=CharacterTokenizer(),
        **splitter_options(max_tokens=140, merge_below_ratio=0.143),
    )
    chunks = saw(splitter, document)

    assert len(chunks) >= 2
    heading_paths = [
        complete_heading_path(chunk.ancestor_headings, chunk.own_heading)
        for chunk in chunks
    ]
    assert any((1, "Overview") in path for path in heading_paths)
    assert any(
        (2, "Details") in path or "## Details" in chunk.body
        for path, chunk in zip(heading_paths, chunks, strict=True)
    )


def test_create_splitter_routes_sibling_and_subtree() -> None:
    options = splitter_options(max_tokens=100, merge_below_ratio=0.0)

    assert isinstance(
        create_splitter("sibling", CharacterTokenizer(), options),
        IncrementalSiblingSplitter,
    )
    assert isinstance(
        create_splitter("subtree", CharacterTokenizer(), options),
        IncrementalSubtreeSplitter,
    )
    assert not issubclass(SubtreeSplitter, SiblingSplitter)


def test_heading_splitter_merges_small_subtree_into_one_chunk() -> None:
    """A small subtree collapses into one chunk; children render once each."""
    document = MarkdownParser().parse(
        HEADING_SPLITTER_FIXTURE, document_title="heading.md"
    )
    splitter = SubtreeSplitter(
        tokenizer=CharacterTokenizer(),
        **splitter_options(max_tokens=1000, merge_below_ratio=0.0),
    )

    chunks = saw(splitter, document)

    assert len(chunks) == 1
    assert chunks[0].ancestor_headings == ()
    assert chunks[0].own_heading == (1, "Parent")
    # The external parent is metadata; each internal child renders once.
    assert chunks[0].body.count("# Parent") == 0
    assert chunks[0].body.count("## One") == 1
    assert chunks[0].body.count("## Two") == 1
    assert "Parent intro." in chunks[0].body
    assert "One body." in chunks[0].body
    assert "Two body." in chunks[0].body


def test_heading_splitter_splits_oversized_section_body() -> None:
    document = MarkdownParser().parse(
        HEADING_OVERSIZED_FIXTURE, document_title="heading.md"
    )
    splitter = SubtreeSplitter(
        tokenizer=CharacterTokenizer(),
        **splitter_options(
            max_tokens=35,
            merge_below_ratio=0.0,
            block_options={"paragraph": BaseParams()},
        ),
    )

    chunks = saw(splitter, document)

    assert len(chunks) > 1
    assert all(chunk.ancestor_headings == () for chunk in chunks)
    assert all(chunk.section_level == 1 for chunk in chunks)
    assert all(chunk.own_heading == (1, "Long") for chunk in chunks)
    assert all(not chunk.body.startswith("# Long") for chunk in chunks)
    assert "Alpha bravo" in chunks[0].body
    assert "juliet." in chunks[-1].body


def test_heading_splitter_splits_oversized_body_with_nosplit_blocks_kept_intact() -> (
    None
):
    """SubtreeSplitter respects nosplit block options for oversized bodies."""
    document = MarkdownParser().parse(
        HEADING_OVERSIZED_FIXTURE, document_title="heading.md"
    )
    splitter = SubtreeSplitter(
        tokenizer=CharacterTokenizer(),
        **splitter_options(
            max_tokens=35,
            merge_below_ratio=0.0,
            block_options={"paragraph": BaseParams(split=False)},
        ),
    )

    chunks = saw(splitter, document)

    # Paragraph is nosplit so the oversized body stays as one chunk
    assert len(chunks) == 1
    assert chunks[0].ancestor_headings == ()
    assert chunks[0].section_level == 1
    assert chunks[0].estimated_token_count > splitter.max_tokens
    assert "Alpha bravo charlie" in chunks[0].body


def test_heading_splitter_respects_empty_section_options() -> None:
    document = MarkdownParser().parse("# Empty\n\n## Child\n\nChild body.")

    default_splitter = SubtreeSplitter(
        tokenizer=CharacterTokenizer(),
        **splitter_options(max_tokens=1000, merge_below_ratio=0.0),
    )
    kept_splitter = SubtreeSplitter(
        tokenizer=CharacterTokenizer(),
        **splitter_options(
            max_tokens=1000,
            merge_below_ratio=0.0,
            skip_empty_sections=False,
        ),
    )
    default_chunks = saw(default_splitter, document)
    kept_chunks = saw(kept_splitter, document)

    # The small subtree collapses to one chunk in both cases.  ``# Empty``
    # has no body of its own, so the only entry is ``## Child`` and the
    # chunk metadata exposes the collapsed subtree root as its own heading.
    assert [chunk.ancestor_headings for chunk in default_chunks] == [()]
    assert [chunk.ancestor_headings for chunk in kept_chunks] == [()]
    assert [chunk.own_heading for chunk in kept_chunks] == [(1, "Empty")]
    assert "# Empty" not in kept_chunks[0].body
    assert "## Child" in kept_chunks[0].body
    assert "Child body." in kept_chunks[0].body


def test_splitter_respects_budget_except_unsplittable_code_fence() -> None:
    """Test that splitter respects token budget except for code fences."""
    document = MarkdownParser().parse(FIXTURE, document_title="sample.md")
    splitter = SiblingSplitter(
        tokenizer=CharacterTokenizer(),
        **splitter_options(max_tokens=180, merge_below_ratio=0.112),
    )
    chunks = saw(splitter, document)

    oversized = [chunk for chunk in chunks if chunk.estimated_token_count > 180]
    if oversized:
        assert all("```" in chunk.body for chunk in oversized)


def test_splitter_deduplicates_shared_parent_heading_in_merged_chunk() -> None:
    document = MarkdownParser().parse(
        MERGED_SECTION_FIXTURE, document_title="development.md"
    )
    splitter = SiblingSplitter(
        tokenizer=CharacterTokenizer(),
        **splitter_options(max_tokens=1000, merge_below_ratio=0.02),
    )
    chunks = saw(splitter, document)

    assert len(chunks) == 1
    assert chunks[0].body.count("# Development Guide") == 0
    assert "## Current Scope" in chunks[0].body
    assert "## Milestones" in chunks[0].body
    assert "### M0" in chunks[0].body
    assert "### M1" in chunks[0].body
    assert "## Suggested Workflow" in chunks[0].body
    assert chunks[0].ancestor_headings == ()
    assert chunks[0].own_heading == (1, "Development Guide")
    assert chunks[0].section_level == 3


def test_splitter_no_longer_holds_options_aggregate() -> None:
    splitter = SiblingSplitter(CharacterTokenizer())
    assert not hasattr(splitter, "options")


def test_splitter_has_no_legacy_isolate_front_matter_argument() -> None:
    import inspect

    assert "isolate_front_matter" not in inspect.signature(SiblingSplitter).parameters


def test_splitter_recursively_descends_heading_levels_when_section_is_oversized() -> (
    None
):
    document = MarkdownParser().parse(
        SIBLING_SECTION_FIXTURE, document_title="sibling.md"
    )
    splitter = SiblingSplitter(
        tokenizer=CharacterTokenizer(),
        **splitter_options(
            max_tokens=90, ideal_max_tokens_ratio=1, merge_below_ratio=0.889
        ),
    )

    chunks = saw(splitter, document)

    assert len(chunks) == 3
    assert chunks[0].body == "Alpha summary."
    assert chunks[0].own_heading == (1, "Alpha")
    assert chunks[1].body == "This subsection stays comfortably under the budget."
    assert chunks[2].body == "This subsection also stays under the budget by itself."
    assert all(chunk.estimated_token_count <= 90 for chunk in chunks)


def test_splitter_checks_whole_document_before_splitting_by_top_level_headings() -> (
    None
):
    document = MarkdownParser().parse(
        MULTI_ROOT_FIXTURE, document_title="multi-root.md"
    )
    splitter = SiblingSplitter(
        tokenizer=CharacterTokenizer(),
        **splitter_options(max_tokens=200, merge_below_ratio=0.1),
    )

    chunks = saw(splitter, document)

    assert len(chunks) == 1
    assert chunks[0].body == "# First\n\nFirst body.\n\n# Second\n\nSecond body."


def test_splitter_greedily_merges_same_level_siblings_before_descending() -> None:
    document = MarkdownParser().parse(
        GREEDY_SIBLING_FIXTURE, document_title="siblings.md"
    )
    splitter = SiblingSplitter(
        tokenizer=CharacterTokenizer(),
        **splitter_options(
            max_tokens=62, ideal_max_tokens_ratio=1, merge_below_ratio=0.323
        ),
    )

    chunks = saw(splitter, document)

    assert len(chunks) == 2
    assert chunks[0].body == "## One\n\nOne body.\n\n## Two\n\nTwo body."
    assert chunks[0].own_heading is None
    assert chunks[1].body == "Three body is a little longer."
    assert chunks[1].own_heading == (2, "Three")
    assert all(chunk.estimated_token_count <= 62 for chunk in chunks)


def test_splitter_exposes_ancestor_headings_for_single_leaf_chunk() -> None:
    document = MarkdownParser().parse(
        THIRD_LEVEL_FIXTURE, document_title="third-level.md"
    )
    splitter = SiblingSplitter(
        tokenizer=CharacterTokenizer(),
        **splitter_options(
            max_tokens=40, ideal_max_tokens_ratio=1, merge_below_ratio=0.0
        ),
    )

    chunks = saw(splitter, document)

    assert chunks[0].ancestor_headings == ((1, "Root"), (2, "Scope"))
    assert chunks[0].own_heading == (3, "A")
    assert chunks[0].section_level == 3
    assert chunks[0].body == "Alpha body."


def test_splitter_exposes_common_ancestor_headings_for_multi_entry_chunk() -> None:
    document = MarkdownParser().parse(
        THIRD_LEVEL_FIXTURE, document_title="third-level.md"
    )
    splitter = SiblingSplitter(
        tokenizer=CharacterTokenizer(),
        **splitter_options(max_tokens=110, merge_below_ratio=0.0),
    )

    chunks = saw(splitter, document)

    assert len(chunks) == 1
    assert chunks[0].ancestor_headings == ()
    assert chunks[0].own_heading == (1, "Root")
    assert chunks[0].body == "## Scope\n\n### A\n\nAlpha body.\n\n### B\n\nBeta body."


def test_splitter_fragment_uses_ancestor_headings_and_keeps_own_title() -> None:
    document = MarkdownParser().parse(
        THIRD_LEVEL_FIXTURE, document_title="third-level.md"
    )
    splitter = SiblingSplitter(
        tokenizer=CharacterTokenizer(),
        **splitter_options(
            max_tokens=50,
            ideal_max_tokens_ratio=1,
            merge_below_ratio=0.0,
        ),
    )

    chunks = saw(splitter, document)

    assert chunks[0].ancestor_headings == ((1, "Root"), (2, "Scope"))
    assert chunks[0].own_heading == (3, "A")
    assert chunks[0].section_level == 3
    assert chunks[0].body == "Alpha body."


def test_splitter_externalizes_own_title_from_body() -> None:
    document = MarkdownParser().parse(
        THIRD_LEVEL_FIXTURE, document_title="third-level.md"
    )
    splitter = SiblingSplitter(
        tokenizer=CharacterTokenizer(),
        **splitter_options(
            max_tokens=30,
            ideal_max_tokens_ratio=1,
            merge_below_ratio=0.0,
            heading_sensitive=False,
        ),
    )

    chunks = saw(splitter, document)

    assert chunks[0].ancestor_headings == ((1, "Root"), (2, "Scope"))
    assert chunks[0].section_level == 3
    assert chunks[0].own_heading == (3, "A")
    assert chunks[0].body == "Alpha body."


def test_splitter_body_includes_headings_by_default() -> None:
    document = MarkdownParser().parse(
        MULTI_ROOT_FIXTURE, document_title="multi-root.md"
    )
    splitter = SiblingSplitter(
        tokenizer=CharacterTokenizer(),
        **splitter_options(max_tokens=200, merge_below_ratio=0.0),
    )

    chunks = saw(splitter, document)

    assert len(chunks) == 1
    assert chunks[0].body == "# First\n\nFirst body.\n\n# Second\n\nSecond body."


def test_splitter_body_includes_nested_headings_by_default() -> None:
    document = MarkdownParser().parse(
        THIRD_LEVEL_FIXTURE, document_title="third-level.md"
    )
    splitter = SiblingSplitter(
        tokenizer=CharacterTokenizer(),
        **splitter_options(
            max_tokens=60,
            ideal_max_tokens_ratio=1,
            merge_below_ratio=0.0,
        ),
    )

    chunks = saw(splitter, document)

    assert len(chunks) == 1
    assert chunks[0].body == ("## Scope\n\n### A\n\nAlpha body.\n\n### B\n\nBeta body.")


def test_splitter_measures_section_token_counts_bottom_up() -> None:
    document = MarkdownParser().parse("# A\n\nBody", document_title="tokens.md")
    splitter = IncrementalSiblingSplitter(
        tokenizer=CharacterTokenizer(),
        **splitter_options(
            max_tokens=9,
            ideal_max_tokens_ratio=1,
            merge_below_ratio=0.0,
            block_options={},
        ),
    )

    measured_root = IncrementalCountingContext(splitter).prepare(document.root)
    chunks = saw(splitter, document)

    measured_section = measured_root.children[0]
    assert measured_section.body_tokens == len("Body")
    assert measured_section.title_tokens == len("# A")
    assert measured_section.subtree_tokens == measured_section.body_tokens
    assert not hasattr(document.root.children[0], "body_token_count")
    assert not hasattr(document.root.children[0], "title_token_count")
    assert not hasattr(document.root.children[0], "subtree_token_count")
    assert len(chunks) == 1
    assert chunks[0].body == "Body"
    assert chunks[0].estimated_token_count == len("# A\n\nBody")
    assert chunks[0].token_count == len("# A\n\nBody")


def test_splitter_splits_when_rendered_heading_budget_is_tight() -> None:
    document = MarkdownParser().parse("# A\n\nBody", document_title="estimated.md")
    splitter = SiblingSplitter(
        tokenizer=CharacterTokenizer(),
        **splitter_options(
            max_tokens=7,
            merge_below_ratio=0.0,
            block_options={},
        ),
    )

    chunks = saw(splitter, document)

    assert len(chunks) == 2
    assert "".join(chunk.body for chunk in chunks) == "Body"
    assert all(chunk.token_count <= splitter.max_tokens for chunk in chunks)


@pytest.mark.parametrize(
    "splitter_class", [SiblingSplitter, IncrementalSiblingSplitter]
)
def test_splitter_reserves_external_heading_separator(
    splitter_class,
) -> None:
    document = MarkdownParser().parse("# A\n\nBody")
    splitter = splitter_class(
        tokenizer=CharacterTokenizer(),
        **splitter_options(
            max_tokens=7,
            ideal_max_tokens_ratio=1,
            merge_below_ratio=0.0,
            block_options={},
        ),
    )

    chunks = saw(splitter, document)

    assert [chunk.body for chunk in chunks] == ["Bo", "dy"]
    assert all(chunk.token_count == 7 for chunk in chunks)


def test_estimated_tokens_do_not_include_trailing_separator_for_last_block() -> None:
    document = MarkdownParser().parse(
        "# A\n\nOne\n\nTwo",
        document_title="multi-block.md",
    )
    splitter = SiblingSplitter(
        tokenizer=CharacterTokenizer(),
        **splitter_options(max_tokens=100, merge_below_ratio=0.0),
    )

    chunks = saw(splitter, document)

    assert len(chunks) == 1
    assert chunks[0].body == "One\n\nTwo"
    assert chunks[0].estimated_token_count == chunks[0].token_count
    assert chunks[0].estimated_token_count == len("# A\n\nOne\n\nTwo")


def test_estimated_tokens_do_not_use_tail_window_between_blocks() -> None:
    long_block = "a" * 80
    document = MarkdownParser().parse(
        f"# A\n\n{long_block}\n\nb",
        document_title="block-join.md",
    )
    tokenizer = RecordingTokenizer()
    splitter = IncrementalSiblingSplitter(
        tokenizer=tokenizer,
        **splitter_options(max_tokens=500, merge_below_ratio=0.0),
    )

    chunks = saw(splitter, document)

    assert len(chunks) == 1
    assert chunks[0].estimated_token_count == chunks[0].token_count
    assert f"{long_block}\n\n" in tokenizer.counted
    assert f"{long_block[-64:]}\n\n" not in tokenizer.counted


def test_entry_merge_uses_tail_window_only_between_entry_groups() -> None:
    long_body = "a" * 80
    tokenizer = RecordingTokenizer()
    splitter = IncrementalSiblingSplitter(
        tokenizer=tokenizer,
        **splitter_options(max_tokens=500, merge_below_ratio=0.0),
    )
    heading_path = ((1, "A"),)
    heading_tc = len("# A")
    left = ChunkDraft(
        entries=[
            Entry(
                headings=heading_path,
                body=long_body,
                start_line=1,
                end_line=1,
                body_token_count=len(long_body),
            )
        ],
        headings=heading_path,
        own_heading=heading_path[-1],
        headings_token_count=heading_tc,
        body_token_count=len(long_body),
        token_count=heading_tc + len(long_body),
    )
    right = ChunkDraft(
        entries=[
            Entry(
                headings=heading_path,
                body="b",
                start_line=2,
                end_line=2,
                body_token_count=1,
            )
        ],
        headings=heading_path,
        own_heading=heading_path[-1],
        headings_token_count=heading_tc,
        body_token_count=1,
        token_count=heading_tc + 1,
    )

    merged = splitter._merge_drafts(left, right)

    assert merged.token_count == len("# A\n\n") + len(long_body + "\n\nb")
    assert f"{long_body}\n\n" not in tokenizer.counted
    assert f"{long_body[-8:]}\n\n" in tokenizer.counted


def test_heading_estimate_counts_title_once_and_marker_as_one_token() -> None:
    document = MarkdownParser().parse(
        "### Cacheable Title\n\nBody", document_title="tokens.md"
    )
    tokenizer = RecordingTokenizer()
    splitter = IncrementalSiblingSplitter(
        tokenizer=tokenizer,
        **splitter_options(max_tokens=100, merge_below_ratio=0.0),
    )

    measured_root = IncrementalCountingContext(splitter).prepare(document.root)

    measured_section = measured_root.children[0]
    assert measured_section.title_tokens == len("### Cacheable Title")
    assert "### Cacheable Title" in tokenizer.counted


def test_estimated_tokens_include_rendered_heading_path() -> None:
    document = MarkdownParser().parse(
        THIRD_LEVEL_FIXTURE, document_title="third-level.md"
    )

    splitter = SiblingSplitter(
        tokenizer=CharacterTokenizer(),
        **splitter_options(max_tokens=100, merge_below_ratio=0.0),
    )
    chunks = saw(splitter, document)

    assert chunks[0].own_heading == (1, "Root")
    assert chunks[0].body.startswith("## Scope\n\n")
    assert chunks[0].estimated_token_count >= chunks[0].token_count


def test_splitter_does_not_count_oversized_section_rendering_for_budget_trials() -> (
    None
):
    markdown = """# Parent

## One

One body.

## Two

Two body.

## Three

Three body.
"""
    document = MarkdownParser().parse(markdown, document_title="recording.md")
    tokenizer = RecordingTokenizer()
    splitter = IncrementalSiblingSplitter(
        tokenizer=tokenizer,
        **splitter_options(max_tokens=35, merge_below_ratio=0.0),
    )

    chunks = saw(splitter, document)

    oversized_rendering = "# Parent\n\n## One\n\nOne body.\n\n## Two\n\nTwo body.\n\n## Three\n\nThree body."
    assert oversized_rendering not in tokenizer.counted
    assert all(chunk.estimated_token_count <= 35 for chunk in chunks)


def test_section_chunk_estimate_includes_heading_tokens_without_entries() -> None:
    document = MarkdownParser().parse(
        THIRD_LEVEL_FIXTURE, document_title="third-level.md"
    )
    splitter = IncrementalSiblingSplitter(
        tokenizer=CharacterTokenizer(),
        **splitter_options(max_tokens=100, merge_below_ratio=0.0),
    )
    measured_root = IncrementalCountingContext(splitter).prepare(document.root)
    measured_scope = measured_root.children[0].children[0]

    assert measured_scope.subtree_tokens == 37


def test_section_view_caches_single_chunk_eligibility_from_standalone_blocks() -> None:
    document = MarkdownParser().parse(
        """# Root

Intro.

## Plain

Plain body.

## With Table

| Data |
|------|
| val  |
""",
        document_title="standalone-cache.md",
    )
    splitter = IncrementalSiblingSplitter(
        tokenizer=CharacterTokenizer(),
        **splitter_options(
            max_tokens=500,
            merge_below_ratio=0.0,
            block_options={"table": BaseParams(isolated=True)},
        ),
    )

    measured_root = IncrementalCountingContext(splitter).prepare(document.root)
    measured_h1 = measured_root.children[0]
    measured_plain = measured_h1.children[0]
    measured_table = measured_h1.children[1]

    assert measured_plain.can_emit_as_single_chunk is True
    assert measured_table.can_emit_as_single_chunk is False
    assert measured_h1.can_emit_as_single_chunk is False
    assert measured_root.can_emit_as_single_chunk is False

    disabled_splitter = IncrementalSiblingSplitter(
        tokenizer=CharacterTokenizer(),
        **splitter_options(
            max_tokens=500,
            merge_below_ratio=0.0,
            block_options={},
        ),
    )

    measured_disabled_root = IncrementalCountingContext(disabled_splitter).prepare(
        document.root
    )

    assert measured_disabled_root.can_emit_as_single_chunk is True
    assert (
        measured_disabled_root.children[0].children[1].can_emit_as_single_chunk is True
    )


def test_splitter_rejects_invalid_ideal_max_tokens_ratio() -> None:
    try:
        SiblingSplitter(
            tokenizer=CharacterTokenizer(),
            **splitter_options(max_tokens=10, ideal_max_tokens_ratio=0),
        )
    except ValueError as exc:
        assert str(exc) == "ideal_max_tokens_ratio must be greater than 0 and at most 1"
    else:
        raise AssertionError("Expected ideal_max_tokens_ratio validation to fail")


def test_sibling_splitter_uses_ideal_budget_for_initial_splitting() -> None:
    document = MarkdownParser().parse(
        "# A\n\nalpha1\n\nbravo2",
        document_title="ideal-budget.md",
    )
    splitter = SiblingSplitter(
        tokenizer=CharacterTokenizer(),
        **splitter_options(
            max_tokens=30,
            ideal_max_tokens_ratio=0.5,
            merge_below_ratio=0.0,
        ),
    )

    chunks = saw(splitter, document)

    assert [chunk.body for chunk in chunks] == [
        "alpha1",
        "bravo2",
    ]
    assert all(chunk.token_count <= 15 for chunk in chunks)


def test_merge_small_chunks_can_exceed_ideal_budget_up_to_max_tokens() -> None:
    document = MarkdownParser().parse(
        "# A\n\nalpha1\n\nbravo2",
        document_title="ideal-budget.md",
    )
    splitter = SiblingSplitter(
        tokenizer=CharacterTokenizer(),
        **splitter_options(
            max_tokens=30,
            ideal_max_tokens_ratio=0.5,
            merge_below_ratio=0.967,
        ),
    )

    chunks = saw(splitter, document)

    assert [chunk.body for chunk in chunks] == ["alpha1\n\nbravo2"]
    assert 15 < chunks[0].token_count <= 30


def test_merge_small_chunks_combines_sibling_sections_with_same_parent() -> None:
    document = MarkdownParser().parse(
        "# Parent\n\n## One\n\nA\n\n## Two\n\nB",
        document_title="same-parent.md",
    )
    splitter = SiblingSplitter(
        tokenizer=CharacterTokenizer(),
        **splitter_options(
            max_tokens=40,
            ideal_max_tokens_ratio=0.8,
            merge_below_ratio=0.975,
        ),
    )

    chunks = saw(splitter, document)

    assert [chunk.body for chunk in chunks] == ["## One\n\nA\n\n## Two\n\nB"]
    assert chunks[0].estimated_token_count == chunks[0].token_count
    assert 20 < chunks[0].token_count <= 40


def test_merge_below_ratio_does_not_merge_past_rendered_budget() -> None:
    document = MarkdownParser().parse(
        "# A\n\n" + "x " * 31 + "\n\ny",
        document_title="merge-budget.md",
    )
    splitter = SiblingSplitter(
        tokenizer=CharacterTokenizer(),
        **splitter_options(
            max_tokens=60,
            ideal_max_tokens_ratio=1,
            merge_below_ratio=0.167,
            block_options=markdown_block_options(),
        ),
    )

    chunks = saw(splitter, document)

    assert [chunk.token_count for chunk in chunks] == [60, 13]
    assert chunks[1].body == "x x x\n\ny"
    assert all(chunk.estimated_token_count <= 62 for chunk in chunks)


def test_merge_below_ratio_zero_disables_merging() -> None:
    document = MarkdownParser().parse(
        "# A\n\nalpha1\n\nbravo2",
        document_title="merge-none.md",
    )
    splitter = SiblingSplitter(
        tokenizer=CharacterTokenizer(),
        **splitter_options(
            max_tokens=30,
            ideal_max_tokens_ratio=0.5,
            merge_below_ratio=0.0,
        ),
    )

    chunks = saw(splitter, document)

    # With merging disabled, the two short tails stay as separate chunks.
    assert [chunk.body for chunk in chunks] == [
        "alpha1",
        "bravo2",
    ]


def test_merge_below_ratio_absorbs_same_parent_paragraph_tails() -> None:
    splitter = SiblingSplitter(
        tokenizer=CharacterTokenizer(),
        **splitter_options(max_tokens=100, merge_below_ratio=0.25),
    )
    heading_path = ((1, "A"),)
    heading_tc = len("# A")
    left = ChunkDraft(
        entries=[
            Entry(
                headings=heading_path,
                body="section body",
                start_line=1,
                end_line=1,
                body_token_count=len("section body"),
            )
        ],
        headings=heading_path,
        own_heading=heading_path[-1],
        headings_token_count=heading_tc,
        body_token_count=len("section body"),
        token_count=heading_tc + len("section body"),
        split_origin="section",
    )
    section_tail = ChunkDraft(
        entries=[
            Entry(
                headings=heading_path,
                body="tiny section",
                start_line=2,
                end_line=2,
                body_token_count=len("tiny section"),
            )
        ],
        headings=heading_path,
        own_heading=heading_path[-1],
        headings_token_count=heading_tc,
        body_token_count=len("tiny section"),
        token_count=heading_tc + len("tiny section"),
        split_origin="section",
    )
    fragment_tail = ChunkDraft(
        entries=[
            Entry(
                headings=heading_path,
                body="tiny fragment",
                start_line=3,
                end_line=3,
                body_token_count=len("tiny fragment"),
            )
        ],
        headings=heading_path,
        own_heading=heading_path[-1],
        headings_token_count=heading_tc,
        body_token_count=len("tiny fragment"),
        token_count=heading_tc + len("tiny fragment"),
        split_origin="fragment",
    )
    text_piece_tail = ChunkDraft(
        entries=[
            Entry(
                headings=heading_path,
                body="tiny text",
                start_line=4,
                end_line=4,
                body_token_count=len("tiny text"),
            )
        ],
        headings=heading_path,
        own_heading=heading_path[-1],
        headings_token_count=heading_tc,
        body_token_count=len("tiny text"),
        token_count=heading_tc + len("tiny text"),
        split_origin="text_piece",
    )

    assert len(splitter._merge_small_chunks([left, section_tail])[0].entries) == 2
    assert len(splitter._merge_small_chunks([left, fragment_tail])[0].entries) == 2
    assert len(splitter._merge_small_chunks([left, text_piece_tail])[0].entries) == 2


def test_splitter_keeps_oversized_lists_intact_when_in_nosplit_kinds() -> None:
    document = MarkdownParser().parse(LIST_FIXTURE, document_title="list.md")
    splitter = SiblingSplitter(
        tokenizer=CharacterTokenizer(),
        **splitter_options(
            max_tokens=20,
            merge_below_ratio=0.0,
            block_options={"list": BaseParams(split=False)},
        ),
    )

    chunks = saw(splitter, document)

    assert len(chunks) == 1
    assert chunks[0].body == LIST_FIXTURE.strip()
    assert chunks[0].token_count > 20


def test_splitter_can_split_oversized_lists_by_default() -> None:
    document = MarkdownParser().parse(LIST_FIXTURE, document_title="list.md")
    splitter = SiblingSplitter(
        tokenizer=CharacterTokenizer(),
        **splitter_options(
            max_tokens=20,
            ideal_max_tokens_ratio=1,
            merge_below_ratio=0.0,
            block_options=markdown_block_options(),
        ),
    )

    chunks = saw(splitter, document)

    assert [chunk.body for chunk in chunks] == [
        "- alpha alpha",
        "alpha alpha",
        "- beta beta beta",
        "beta",
        "- gamma gamma",
        "gamma gamma",
    ]
    assert all(chunk.token_count <= 20 for chunk in chunks)
    assert all(chunk.body_token_count <= 20 for chunk in chunks)
    assert all(chunk.estimated_token_count <= 22 for chunk in chunks)


def test_splitter_splits_oversized_tables_by_rows_with_repeated_header() -> None:
    md = """# Data

| Name | Value |
| ---- | ----- |
| Alpha | 100 |
| Beta | 200 |
| Gamma | 300 |
| Delta | 400 |
"""
    document = MarkdownParser().parse(md, document_title="table.md")
    splitter = SiblingSplitter(
        tokenizer=CharacterTokenizer(),
        **splitter_options(
            max_tokens=28,
            ideal_max_tokens_ratio=1,
            merge_below_ratio=0.0,
            block_options={"table": BaseParams(isolated=True)},
        ),
    )

    chunks = saw(splitter, document)

    assert len(chunks) == 4
    assert all(chunk.chunk_type == "table" for chunk in chunks)
    assert all("| Name | Value |" in chunk.body for chunk in chunks)
    assert all("| ---- | ----- |" in chunk.body for chunk in chunks)
    assert [chunk.body.splitlines()[-1] for chunk in chunks] == [
        "| Alpha | 100 |",
        "| Beta | 200 |",
        "| Gamma | 300 |",
        "| Delta | 400 |",
    ]


def test_splitter_can_omit_repeated_header_for_split_table_pieces() -> None:
    md = """# Data

| Name | Value |
| ---- | ----- |
| Alpha | 100 |
| Beta | 200 |
| Gamma | 300 |
| Delta | 400 |
"""
    document = MarkdownParser().parse(md, document_title="table.md")
    splitter = SiblingSplitter(
        tokenizer=CharacterTokenizer(),
        **splitter_options(
            max_tokens=28,
            ideal_max_tokens_ratio=1,
            merge_below_ratio=0.0,
            block_options={
                "table": TableBlockParams(
                    isolated=True,
                    repeat_header=False,
                )
            },
        ),
    )

    chunks = saw(splitter, document)

    assert len(chunks) == 4
    assert "| Name | Value |" in chunks[0].body
    assert "| ---- | ----- |" in chunks[0].body
    assert all("| Name | Value |" not in chunk.body for chunk in chunks[1:])
    assert all("| ---- | ----- |" not in chunk.body for chunk in chunks[1:])
    assert [chunk.body.splitlines()[-1] for chunk in chunks] == [
        "| Alpha | 100 |",
        "| Beta | 200 |",
        "| Gamma | 300 |",
        "| Delta | 400 |",
    ]


def test_splitter_keeps_oversized_tables_intact_when_in_nosplit_kinds() -> None:
    md = """| Name | Value |
| ---- | ----- |
| Alpha | 100 |
| Beta | 200 |
| Gamma | 300 |
| Delta | 400 |
"""
    document = MarkdownParser().parse(md, document_title="table.md")
    splitter = SiblingSplitter(
        tokenizer=CharacterTokenizer(),
        **splitter_options(
            max_tokens=58,
            ideal_max_tokens_ratio=1,
            merge_below_ratio=0.0,
            block_options={"table": BaseParams(split=False)},
        ),
    )

    chunks = saw(splitter, document)

    assert len(chunks) == 1
    assert chunks[0].body == md.strip()
    assert chunks[0].token_count > 58


def test_splitter_uses_block_max_tokens_for_table_row_packing() -> None:
    md = """| Name | Value |
| ---- | ----- |
| Alpha | 100 |
| Beta | 200 |
| Gamma | 300 |
"""
    document = MarkdownParser().parse(md, document_title="table.md")
    splitter = SiblingSplitter(
        tokenizer=CharacterTokenizer(),
        **splitter_options(
            max_tokens=79,
            ideal_max_tokens_ratio=1,
            merge_below_ratio=0.0,
            block_options={"table": BaseParams(max_tokens=60)},
        ),
    )

    chunks = saw(splitter, document)

    assert len(chunks) == 3
    assert all("| Name | Value |" in chunk.body for chunk in chunks)
    assert [chunk.body.splitlines()[-1] for chunk in chunks] == [
        "| Alpha | 100 |",
        "| Beta | 200 |",
        "| Gamma | 300 |",
    ]


def test_splitter_preserves_oversized_single_table_rows() -> None:
    md = """| Name | Value |
| ---- | ----- |
| Alpha | very very very very very very very very long |
| Beta | short |
"""
    document = MarkdownParser().parse(md, document_title="table.md")
    splitter = SiblingSplitter(
        tokenizer=CharacterTokenizer(),
        **splitter_options(
            max_tokens=58,
            ideal_max_tokens_ratio=1,
            merge_below_ratio=0.0,
            block_options={"table": BaseParams(isolated=True)},
        ),
    )

    chunks = saw(splitter, document)

    assert len(chunks) == 2
    assert "| Alpha | very very very very very very very very long |" in chunks[0].body
    assert chunks[0].estimated_token_count > 58
    assert "| Beta | short |" in chunks[1].body
    assert all("| ---- | ----- |" in chunk.body for chunk in chunks)


def test_splitter_can_split_oversized_code_fences_when_enabled() -> None:
    document = MarkdownParser().parse(CODE_FENCE_FIXTURE, document_title="code.md")
    splitter = SiblingSplitter(
        tokenizer=CharacterTokenizer(),
        **splitter_options(
            max_tokens=28,
            ideal_max_tokens_ratio=1,
            merge_below_ratio=0.0,
            block_options={"code_fence": BaseParams()},
        ),
    )

    chunks = saw(splitter, document)

    prefix = "```python\n"
    suffix = "\n```"
    assert all(chunk.body.startswith(prefix) for chunk in chunks)
    assert all(chunk.body.endswith(suffix) for chunk in chunks)
    assert (
        "".join(chunk.body[len(prefix) : -len(suffix)] for chunk in chunks)
        == document.root.blocks[0].attrs["literal"]
    )
    assert all(chunk.token_count <= 28 for chunk in chunks)
    assert all(chunk.estimated_token_count <= 28 for chunk in chunks)


def test_splitter_never_splits_oversized_urls() -> None:
    document = MarkdownParser().parse(LONG_URL_FIXTURE, document_title="url.md")
    splitter = SiblingSplitter(
        tokenizer=CharacterTokenizer(),
        **splitter_options(
            max_tokens=30,
            merge_below_ratio=0.0,
        ),
    )

    chunks = saw(splitter, document)

    assert len(chunks) == 1
    assert chunks[0].body == LONG_URL_FIXTURE
    assert chunks[0].token_count > 30


FRONT_MATTER_FIXTURE = """---
title: Test Document
author: Alice
date: 2024-01-01
---

# Introduction

This is the introduction.

# Body

Body content here.
"""


def test_front_matter_is_handled_as_normal_block_by_default() -> None:
    document = MarkdownParser().parse(FRONT_MATTER_FIXTURE, document_title="doc.md")
    splitter = SiblingSplitter(
        tokenizer=CharacterTokenizer(),
        **splitter_options(
            max_tokens=500,
            merge_below_ratio=0.0,
        ),
    )

    chunks = saw(splitter, document)

    assert len(chunks) == 1
    assert chunks[0].chunk_id == "chunk-0001"
    assert chunks[0].chunk_type == "paragraph"
    assert (
        "---\ntitle: Test Document\nauthor: Alice\ndate: 2024-01-01\n---"
        in chunks[0].body
    )
    assert "# Introduction" in chunks[0].body
    assert "# Body" in chunks[0].body
    assert chunks[0].start_line == 1
    assert chunks[0].end_line == 13


def test_subtree_splitter_handles_front_matter_as_root_body_chunk() -> None:
    document = MarkdownParser().parse(FRONT_MATTER_FIXTURE, document_title="doc.md")
    splitter = SubtreeSplitter(
        tokenizer=CharacterTokenizer(),
        **splitter_options(max_tokens=100, merge_below_ratio=0.0),
    )

    chunks = saw(splitter, document)

    assert chunks[0].chunk_type == "paragraph"
    assert chunks[0].chunk_id == "chunk-0001"
    assert chunks[0].body == (
        "---\ntitle: Test Document\nauthor: Alice\ndate: 2024-01-01\n---"
    )
    assert [chunk.ancestor_headings for chunk in chunks[1:]] == [(), ()]
    assert [chunk.section_level for chunk in chunks[1:]] == [1, 1]


def test_front_matter_can_be_isolated_with_block_params() -> None:
    document = MarkdownParser().parse(FRONT_MATTER_FIXTURE, document_title="doc.md")
    splitter = SiblingSplitter(
        tokenizer=CharacterTokenizer(),
        **splitter_options(
            max_tokens=500,
            merge_below_ratio=0.0,
            block_options={"front_matter": BaseParams(isolated=True)},
        ),
    )

    chunks = saw(splitter, document)

    assert chunks[0].chunk_id == "chunk-0001"
    assert chunks[0].chunk_type == "front_matter"
    assert chunks[0].body == (
        "---\ntitle: Test Document\nauthor: Alice\ndate: 2024-01-01\n---"
    )
    assert "# Introduction" in chunks[1].body
    assert "# Body" in chunks[1].body


def test_no_front_matter_works_normally() -> None:
    document = MarkdownParser().parse(
        "# Just a heading\n\nSome text.", document_title="doc.md"
    )
    splitter = SiblingSplitter(
        tokenizer=CharacterTokenizer(),
        **splitter_options(
            max_tokens=500,
            merge_below_ratio=0.0,
        ),
    )

    chunks = saw(splitter, document)

    assert chunks[0].chunk_id == "chunk-0001"
    assert chunks[0].own_heading == (1, "Just a heading")
    assert "Just a heading" not in chunks[0].body


THEMATIC_BREAK_FIXTURE = """# Section

First paragraph.

---

Second paragraph.
"""


def test_thematic_break_is_ignored_in_chunk_body() -> None:
    document = MarkdownParser().parse(THEMATIC_BREAK_FIXTURE, document_title="hr.md")
    splitter = SiblingSplitter(
        tokenizer=CharacterTokenizer(),
        **splitter_options(max_tokens=500, merge_below_ratio=0.0),
    )

    chunks = saw(splitter, document)

    assert len(chunks) == 1
    assert "---" not in chunks[0].body
    assert "First paragraph." in chunks[0].body
    assert "Second paragraph." in chunks[0].body


def test_thematic_break_is_ignored_at_chunk_boundary() -> None:
    document = MarkdownParser().parse(THEMATIC_BREAK_FIXTURE, document_title="hr.md")
    splitter = SiblingSplitter(
        tokenizer=CharacterTokenizer(),
        **splitter_options(
            max_tokens=40,
            merge_below_ratio=0.0,
        ),
    )

    chunks = saw(splitter, document)

    assert not any("---" in chunk.body for chunk in chunks)
    assert all(chunk.body.strip() != "---" for chunk in chunks)


def test_thematic_break_at_document_start_is_ignored() -> None:
    md = "---\n\nParagraph text."
    document = MarkdownParser().parse(md, document_title="hr-first.md")
    splitter = SiblingSplitter(
        tokenizer=CharacterTokenizer(),
        **splitter_options(max_tokens=500, merge_below_ratio=0.0),
    )

    chunks = saw(splitter, document)
    assert len(chunks) == 1
    assert "---" not in chunks[0].body
    assert "Paragraph text." in chunks[0].body


def test_thematic_break_after_front_matter_is_ignored_in_body_content() -> None:
    md = "---\ntitle: T\n---\n\n---\n\nBody"
    document = MarkdownParser().parse(md)
    splitter = SiblingSplitter(
        CharacterTokenizer(), max_tokens=100, merge_below_ratio=0.0
    )
    chunks = saw(splitter, document)

    assert len(chunks) == 1
    assert chunks[0].chunk_type == "paragraph"
    assert "---\ntitle: T\n---" in chunks[0].body
    assert chunks[0].body.count("---") == 2
    assert "Body" in chunks[0].body


def test_thematic_break_after_split_list_is_ignored() -> None:
    md = f"- {'a' * 40}\n- {'b' * 40}\n\n---\n\nAfter"
    document = MarkdownParser().parse(md)
    splitter = SiblingSplitter(
        CharacterTokenizer(),
        **splitter_options(
            max_tokens=50,
            merge_below_ratio=0.0,
            block_options={
                "list": BaseParams(),
                "paragraph": BaseParams(),
            },
        ),
    )
    chunks = saw(splitter, document)

    assert not any("---" in chunk.body for chunk in chunks)
    assert all(chunk.body.strip() != "---" for chunk in chunks)


EMPTY_SECTION_FIXTURE = """# Getting Started

This guide walks you through the basics of using our platform.

## Installation

## Troubleshooting

If you encounter issues, check the following.
"""


def test_empty_section_discarded_by_default() -> None:
    """Heading-only chunks are discarded by default."""
    document = MarkdownParser().parse(
        EMPTY_SECTION_FIXTURE, document_title="empty-section.md"
    )
    splitter = SiblingSplitter(
        tokenizer=CharacterTokenizer(),
        **splitter_options(max_tokens=500, merge_below_ratio=0.0),
    )

    chunks = saw(splitter, document)

    assert all(chunk.body.strip() for chunk in chunks)
    assert "This guide walks you through the basics" in chunks[0].body
    assert "If you encounter issues" in chunks[0].body


def test_empty_section_discarded_by_default_with_headings() -> None:
    """Heading-only chunks discarded by default (skip_empty_sections=True)."""
    document = MarkdownParser().parse(
        EMPTY_SECTION_FIXTURE, document_title="empty-section.md"
    )
    splitter = SiblingSplitter(
        tokenizer=CharacterTokenizer(),
        **splitter_options(
            max_tokens=50,
            merge_below_ratio=0.0,
            skip_empty_sections=True,
        ),
    )

    chunks = saw(splitter, document)

    assert all(chunk.body.strip() for chunk in chunks)
    assert not any(
        chunk.ancestor_headings == ((1, "Getting Started"), (2, "Installation"))
        for chunk in chunks
    )


def test_empty_section_kept_when_skip_empty_sections_false() -> None:
    """Heading-only chunks kept when skip_empty_sections=False."""
    document = MarkdownParser().parse(
        EMPTY_SECTION_FIXTURE, document_title="empty-section.md"
    )
    splitter = SiblingSplitter(
        tokenizer=CharacterTokenizer(),
        **splitter_options(
            max_tokens=500,
            merge_below_ratio=0.0,
            skip_empty_sections=False,
        ),
    )

    chunks = saw(splitter, document)

    assert any("## Installation" in chunk.body for chunk in chunks)


def test_empty_section_kept_with_skip_false() -> None:
    """Heading-only chunks are kept when skip_empty_sections=False."""
    document = MarkdownParser().parse(
        EMPTY_SECTION_FIXTURE, document_title="empty-section.md"
    )
    splitter = SiblingSplitter(
        tokenizer=CharacterTokenizer(),
        **splitter_options(
            max_tokens=500,
            merge_below_ratio=0.0,
            skip_empty_sections=False,
        ),
    )

    chunks = saw(splitter, document)

    assert all(chunk.body.strip() for chunk in chunks)
    assert any("Installation" in chunk.body for chunk in chunks)


def test_empty_section_between_non_empty_sections_is_skipped() -> None:
    document = MarkdownParser().parse(
        EMPTY_SECTION_FIXTURE, document_title="empty-section.md"
    )
    splitter = SiblingSplitter(
        tokenizer=CharacterTokenizer(),
        **splitter_options(
            max_tokens=50,
            merge_below_ratio=0.0,
        ),
    )

    chunks = saw(splitter, document)

    assert all(chunk.body.strip() for chunk in chunks)


# --- standalone_blocks tests ---


STANDALONE_TABLE_FIXTURE = """# Doc

Intro paragraph.

| A | B |
|---|---|
| 1 | 2 |

Outro paragraph.
"""

STANDALONE_CODE_FENCE_IN_SECTION = """# Doc

## Section

Some text before.

```python
print("hello")
```

Some text after.
"""


def test_standalone_table_is_isolated_even_when_budget_allows_merge() -> None:
    """Table is emitted as its own chunk even when whole doc fits in budget."""
    document = MarkdownParser().parse(
        STANDALONE_TABLE_FIXTURE, document_title="standalone.md"
    )
    splitter = SiblingSplitter(
        tokenizer=CharacterTokenizer(),
        **splitter_options(
            max_tokens=1000,
            merge_below_ratio=0.0,
            block_options={"table": BaseParams(isolated=True)},
        ),
    )

    chunks = saw(splitter, document)

    types = [c.chunk_type for c in chunks]
    assert "table" in types
    table_chunks = [c for c in chunks if c.chunk_type == "table"]
    assert len(table_chunks) == 1
    assert "| A | B |" in table_chunks[0].body
    assert "Intro paragraph." not in table_chunks[0].body
    assert "Outro paragraph." not in table_chunks[0].body
    assert any("Intro" in c.body for c in chunks)
    assert any("Outro" in c.body for c in chunks)


def test_standalone_blocks_empty_frozenset_restores_merge_behavior() -> None:
    """Empty standalone_kinds merges table back with paragraphs."""
    document = MarkdownParser().parse(
        STANDALONE_TABLE_FIXTURE, document_title="standalone.md"
    )
    splitter = SiblingSplitter(
        tokenizer=CharacterTokenizer(),
        **splitter_options(
            max_tokens=1000,
            merge_below_ratio=0.0,
            block_options={},
        ),
    )

    chunks = saw(splitter, document)

    assert len(chunks) == 1
    assert "Intro paragraph." in chunks[0].body
    assert "| A | B |" in chunks[0].body
    assert "Outro paragraph." in chunks[0].body
    assert chunks[0].chunk_type == "paragraph"


def test_standalone_chunk_not_merged_by_merge_small_chunks() -> None:
    """Small standalone chunks are not merged back into adjacent paragraphs."""
    document = MarkdownParser().parse(
        STANDALONE_CODE_FENCE_IN_SECTION, document_title="standalone.md"
    )
    splitter = SiblingSplitter(
        tokenizer=CharacterTokenizer(),
        **splitter_options(
            max_tokens=1000,
            merge_below_ratio=0.1,
            block_options={"code_fence": BaseParams(isolated=True)},
        ),
    )

    chunks = saw(splitter, document)

    code_chunks = [c for c in chunks if c.chunk_type == "code_fence"]
    assert len(code_chunks) == 1
    assert 'print("hello")' in code_chunks[0].body
    assert "Some text before." not in code_chunks[0].body
    assert "Some text after." not in code_chunks[0].body


def test_oversized_standalone_code_fence_with_split_oversized() -> None:
    """Oversized standalone code fence splits into independent code chunks."""
    long_code = "```python\n" + "\n".join(f"line{i}" for i in range(30)) + "\n```"
    md = f"# Code\n\n{long_code}"
    document = MarkdownParser().parse(md, document_title="code.md")
    splitter = SiblingSplitter(
        tokenizer=CharacterTokenizer(),
        **splitter_options(
            max_tokens=50,
            merge_below_ratio=0.0,
            block_options={"code_fence": BaseParams(isolated=True)},
        ),
    )

    chunks = saw(splitter, document)

    assert len(chunks) > 1
    assert all(c.chunk_type == "code_fence" for c in chunks)
    assert all("```python" in c.body for c in chunks)
    assert all(c.body.endswith("```") for c in chunks)


def test_oversized_standalone_code_fence_without_split_stays_intact() -> None:
    """Oversized standalone code fence stays as one chunk when nosplit_kinds includes it."""
    long_code = "```python\n" + "\n".join(f"line{i}" for i in range(30)) + "\n```"
    md = f"# Code\n\n{long_code}"
    document = MarkdownParser().parse(md, document_title="code.md")
    splitter = SiblingSplitter(
        tokenizer=CharacterTokenizer(),
        **splitter_options(
            max_tokens=50,
            merge_below_ratio=0.0,
            block_options={"code_fence": BaseParams(isolated=True, split=False)},
        ),
    )

    chunks = saw(splitter, document)

    assert len(chunks) == 1
    assert chunks[0].chunk_type == "code_fence"
    assert chunks[0].estimated_token_count > 50


def test_subtree_splitter_isolates_standalone_blocks_in_body() -> None:
    """SubtreeSplitter isolates standalone blocks from direct body."""
    md = """# Doc

Intro.

| A |
|---|
| 1 |

Outro.

## Child

Child body.
"""
    document = MarkdownParser().parse(md, document_title="section.md")
    splitter = SubtreeSplitter(
        tokenizer=CharacterTokenizer(),
        **splitter_options(
            max_tokens=1000,
            merge_below_ratio=0.0,
            block_options={"table": BaseParams(isolated=True)},
        ),
    )

    chunks = saw(splitter, document)

    table_chunks = [c for c in chunks if c.chunk_type == "table"]
    assert len(table_chunks) == 1
    assert "| A |" in table_chunks[0].body
    assert "Intro." not in table_chunks[0].body
    assert any("Child body." in c.body for c in chunks)


def test_standalone_block_preserves_heading_context() -> None:
    """Standalone chunk retains heading breadcrumbs."""
    document = MarkdownParser().parse(
        STANDALONE_CODE_FENCE_IN_SECTION, document_title="headings.md"
    )
    splitter = SiblingSplitter(
        tokenizer=CharacterTokenizer(),
        **splitter_options(
            max_tokens=1000,
            merge_below_ratio=0.0,
            block_options={"code_fence": BaseParams(isolated=True)},
        ),
    )

    chunks = saw(splitter, document)
    code_chunks = [c for c in chunks if c.chunk_type == "code_fence"]

    assert len(code_chunks) == 1
    assert code_chunks[0].ancestor_headings == ((1, "Doc"),)
    assert code_chunks[0].section_level == 2


def test_standalone_blocks_in_nested_section_tree() -> None:
    """Standalone blocks in nested children prevent whole-tree merge."""
    md = """# Root

## Parent

Parent intro.

### Child

| Data |
|------|
| val  |

"""
    document = MarkdownParser().parse(md, document_title="nested.md")
    splitter = SiblingSplitter(
        tokenizer=CharacterTokenizer(),
        **splitter_options(
            max_tokens=500,
            merge_below_ratio=0.0,
            block_options={"table": BaseParams(isolated=True)},
        ),
    )

    chunks = saw(splitter, document)

    table_chunks = [c for c in chunks if c.chunk_type == "table"]
    assert len(table_chunks) == 1
    assert "Parent intro." not in table_chunks[0].body


# ---------------------------------------------------------------------------
# block_max_tokens -- per-block-kind budget overrides
# ---------------------------------------------------------------------------


def test_block_max_tokens_defaults_to_none() -> None:
    """Public block configs default max_tokens to None."""
    assert BlockConfig(BlockKind.PARAGRAPH).max_tokens is None


def test_per_block_max_tokens_overrides_budget_for_paragraph() -> None:
    """Paragraph splitting respects per-block max_tokens override."""
    # No heading so prefix_tokens=0 and budget equals the override directly.
    long_para = " ".join(f"word{i}" for i in range(100))
    document = MarkdownParser().parse(long_para, document_title="override.md")
    splitter = SiblingSplitter(
        tokenizer=CharacterTokenizer(),
        **splitter_options(
            max_tokens=500,
            ideal_max_tokens_ratio=1,
            merge_below_ratio=0.0,
            block_options={"paragraph": BaseParams(max_tokens=30)},
        ),
    )

    chunks = saw(splitter, document)

    # With a 30-token override the paragraph should be split into many chunks
    assert len(chunks) > 1
    assert all(c.body_token_count <= 30 for c in chunks)
    assert all(c.token_count <= 32 for c in chunks)


def test_per_block_max_tokens_falls_back_to_unified_max_tokens() -> None:
    """Block kinds not in the override dict use the unified budget."""
    # Short paragraph (30 words ≈ 210 tokens) fits within max_tokens=500.
    short_para = " ".join(f"word{i}" for i in range(30))
    md = f"# Title\n\n{short_para}"
    document = MarkdownParser().parse(md, document_title="fallback.md")
    splitter = SiblingSplitter(
        tokenizer=CharacterTokenizer(),
        **splitter_options(
            max_tokens=500,
            ideal_max_tokens_ratio=1,
            merge_below_ratio=0.0,
            block_options={
                "paragraph": BaseParams(),
                "blockquote": BaseParams(max_tokens=30),
            },
        ),
    )

    chunks = saw(splitter, document)

    # The paragraph fits within 500 tokens → single chunk
    assert len(chunks) == 1


def test_per_block_max_tokens_for_code_fence() -> None:
    """Per-block override works for standalone code fences."""
    long_code = "```python\n" + "\n".join(f"line{i}" for i in range(30)) + "\n```"
    md = f"# Code\n\n{long_code}"
    document = MarkdownParser().parse(md, document_title="code-override.md")
    splitter = SiblingSplitter(
        tokenizer=CharacterTokenizer(),
        **splitter_options(
            max_tokens=500,
            merge_below_ratio=0.0,
            block_options={"code_fence": BaseParams(isolated=True, max_tokens=25)},
        ),
    )

    chunks = saw(splitter, document)

    assert len(chunks) > 1
    assert all(c.chunk_type == "code_fence" for c in chunks)
    assert all("```python" in c.body for c in chunks)
    assert all(c.body.endswith("```") for c in chunks)


def test_per_block_max_tokens_validation_rejects_non_positive() -> None:
    try:
        SiblingSplitter(
            tokenizer=CharacterTokenizer(),
            **splitter_options(
                block_options={"paragraph": BaseParams(max_tokens=0)},
            ),
        )
    except ValueError as exc:
        assert "must be positive" in str(exc)
    else:
        raise AssertionError("Expected non-positive override validation to fail")

    try:
        SiblingSplitter(
            tokenizer=CharacterTokenizer(),
            **splitter_options(
                block_options={"paragraph": BaseParams(max_tokens=-10)},
            ),
        )
    except ValueError as exc:
        assert "must be positive" in str(exc)
    else:
        raise AssertionError("Expected negative override validation to fail")


def test_manual_pipeline_accepts_block_max_tokens() -> None:
    """Direct splitter configuration respects per-block max_tokens."""
    # Large enough that, under the default ``bytes // 3`` counting, the block
    # exceeds ``max_tokens`` and triggers the block-split path where the
    # per-kind ``paragraph`` budget applies.
    long_para = " ".join(f"word{i}" for i in range(400))
    document = MarkdownParser().parse(long_para)
    splitter = SiblingSplitter(
        ApproxByteTokenizer(),
        max_tokens=500,
        ideal_max_tokens_ratio=1,
        merge_below_ratio=0.0,
        block_options=[BlockConfig(BlockKind.PARAGRAPH, max_tokens=30)],
    )
    chunks = saw(splitter, document)
    assert len(chunks) > 1
    assert all(c.token_count <= 30 for c in chunks)


# ---------------------------------------------------------------------------
# SubtreeSplitter block_options consistency with SiblingSplitter
# ---------------------------------------------------------------------------


def test_subtree_splitter_keeps_oversized_lists_intact_when_nosplit() -> None:
    """SubtreeSplitter respects nosplit for lists, same as SiblingSplitter."""
    document = MarkdownParser().parse(LIST_FIXTURE, document_title="list.md")
    splitter = SubtreeSplitter(
        tokenizer=CharacterTokenizer(),
        **splitter_options(
            max_tokens=20,
            merge_below_ratio=0.0,
            block_options={"list": BaseParams(split=False)},
        ),
    )

    chunks = saw(splitter, document)

    assert len(chunks) == 1
    assert chunks[0].body == LIST_FIXTURE.strip()
    assert chunks[0].token_count > 20


def test_subtree_splitter_can_split_oversized_lists_by_default() -> None:
    """SubtreeSplitter splits lists when not in nosplit, same as SiblingSplitter."""
    document = MarkdownParser().parse(LIST_FIXTURE, document_title="list.md")
    splitter = SubtreeSplitter(
        tokenizer=CharacterTokenizer(),
        **splitter_options(
            max_tokens=20,
            ideal_max_tokens_ratio=1,
            merge_below_ratio=0.0,
            block_options=markdown_block_options(),
        ),
    )

    chunks = saw(splitter, document)

    assert len(chunks) > 1
    assert all(chunk.body_token_count <= 20 for chunk in chunks)
    assert all(chunk.estimated_token_count <= 22 for chunk in chunks)


def test_subtree_splitter_splits_oversized_tables_when_isolated() -> None:
    """SubtreeSplitter isolates and splits oversized tables, same as SiblingSplitter."""
    md = """# Data

| Name | Value |
| ---- | ----- |
| Alpha | 100 |
| Beta | 200 |
| Gamma | 300 |
| Delta | 400 |
"""
    document = MarkdownParser().parse(md, document_title="table.md")
    splitter = SubtreeSplitter(
        tokenizer=CharacterTokenizer(),
        **splitter_options(
            max_tokens=58,
            ideal_max_tokens_ratio=1,
            merge_below_ratio=0.0,
            block_options={"table": BaseParams(isolated=True)},
        ),
    )

    chunks = saw(splitter, document)

    table_chunks = [c for c in chunks if c.chunk_type == "table"]
    assert len(table_chunks) > 1
    assert all("| Name | Value |" in c.body for c in table_chunks)
    assert all("| ---- | ----- |" in c.body for c in table_chunks)


def test_subtree_splitter_can_omit_repeated_header_for_split_tables() -> None:
    """SubtreeSplitter uses the same table params as SiblingSplitter."""
    md = """# Data

| Name | Value |
| ---- | ----- |
| Alpha | 100 |
| Beta | 200 |
| Gamma | 300 |
| Delta | 400 |
"""
    document = MarkdownParser().parse(md, document_title="table.md")
    splitter = SubtreeSplitter(
        tokenizer=CharacterTokenizer(),
        **splitter_options(
            max_tokens=58,
            ideal_max_tokens_ratio=1,
            merge_below_ratio=0.0,
            block_options={
                "table": TableBlockParams(
                    isolated=True,
                    repeat_header=False,
                )
            },
        ),
    )

    chunks = saw(splitter, document)

    table_chunks = [c for c in chunks if c.chunk_type == "table"]
    assert len(table_chunks) > 1
    assert "| Name | Value |" in table_chunks[0].body
    assert all("| Name | Value |" not in c.body for c in table_chunks[1:])


def test_subtree_splitter_keeps_oversized_tables_intact_when_nosplit() -> None:
    """SubtreeSplitter keeps oversized tables intact when nosplit, same as SiblingSplitter."""
    md = """# Data

| Name | Value |
| ---- | ----- |
| Alpha | 100 |
| Beta | 200 |
| Gamma | 300 |
| Delta | 400 |
"""
    document = MarkdownParser().parse(md, document_title="table.md")
    splitter = SubtreeSplitter(
        tokenizer=CharacterTokenizer(),
        **splitter_options(
            max_tokens=58,
            ideal_max_tokens_ratio=1,
            merge_below_ratio=0.0,
            block_options={"table": BaseParams(split=False)},
        ),
    )

    chunks = saw(splitter, document)

    assert len(chunks) == 1
    assert chunks[0].token_count > 58


def test_subtree_splitter_uses_per_block_max_tokens() -> None:
    """SubtreeSplitter respects per-block max_tokens, same as SiblingSplitter."""
    long_para = " ".join(f"word{i}" for i in range(100))
    document = MarkdownParser().parse(long_para, document_title="override.md")
    splitter = SubtreeSplitter(
        tokenizer=CharacterTokenizer(),
        **splitter_options(
            max_tokens=500,
            ideal_max_tokens_ratio=1,
            merge_below_ratio=0.0,
            block_options={"paragraph": BaseParams(max_tokens=30)},
        ),
    )

    chunks = saw(splitter, document)

    assert len(chunks) > 1
    assert all(c.body_token_count <= 30 for c in chunks)
    assert all(c.token_count <= 32 for c in chunks)


def test_subtree_splitter_merges_small_fragments() -> None:
    """SubtreeSplitter merges small fragments from body splitting, same as SiblingSplitter."""
    document = MarkdownParser().parse(
        "# A\n\nalpha1\n\nbravo2",
        document_title="merge.md",
    )
    splitter = SubtreeSplitter(
        tokenizer=CharacterTokenizer(),
        **splitter_options(
            max_tokens=30,
            ideal_max_tokens_ratio=0.5,
            merge_below_ratio=0.967,
        ),
    )

    chunks = saw(splitter, document)

    assert [chunk.body for chunk in chunks] == ["alpha1\n\nbravo2"]
    assert 15 < chunks[0].token_count <= 30


def test_subtree_splitter_uses_body_not_subtree_for_oversize_check() -> None:
    """SubtreeSplitter checks body tokens (not subtree) for the oversize decision."""
    md = (
        """# Parent

Small body.

## Child

"""
        + "Alpha bravo charlie delta echo foxtrot golf hotel india juliet kilo lima mike."
    )
    document = MarkdownParser().parse(md, document_title="body-vs-subtree.md")
    splitter = SubtreeSplitter(
        tokenizer=CharacterTokenizer(),
        **splitter_options(
            max_tokens=50,
            merge_below_ratio=0.0,
            block_options=markdown_block_options(),
        ),
    )

    chunks = saw(splitter, document)

    # Parent body ("Small body.") fits budget → single chunk despite large subtree
    parent_chunks = [c for c in chunks if c.section_level == 1]
    assert len(parent_chunks) == 1
    assert "Small body." in parent_chunks[0].body
    # Child body is oversized → split into multiple chunks
    child_chunks = [
        c
        for c in chunks
        if c.ancestor_headings == ((1, "Parent"),) and c.section_level == 2
    ]
    assert len(child_chunks) > 1
    child_bodies = " ".join(c.body for c in child_chunks)
    assert "Alpha" in child_bodies
    assert "mike." in child_bodies


def test_splitter_default_uses_approx_byte_tokenizer() -> None:
    from lumberjack.tokenizer import ApproxByteTokenizer

    splitter = create_splitter("sibling")
    assert isinstance(splitter.tokenizer, ApproxByteTokenizer)


def test_subtree_splitter_merges_subtree_when_within_budget() -> None:
    """Subtree whose total rendered tokens <= ideal_max_tokens collapses to one chunk."""
    fixture = """# Parent

Parent intro.

## One

One body.

## Two

Two body.
"""
    document = MarkdownParser().parse(fixture, document_title="t.md")
    splitter = SubtreeSplitter(
        tokenizer=CharacterTokenizer(),
        **splitter_options(max_tokens=1000, merge_below_ratio=0.0),
    )

    chunks = saw(splitter, document)

    assert len(chunks) == 1
    assert chunks[0].ancestor_headings == ()
    assert chunks[0].own_heading == (1, "Parent")
    # Whole subtree rendered into one body
    assert "Parent intro." in chunks[0].body
    assert "## One" in chunks[0].body
    assert "One body." in chunks[0].body
    assert "## Two" in chunks[0].body
    assert "Two body." in chunks[0].body


def test_subtree_splitter_does_not_merge_when_subtree_has_standalone() -> None:
    """Standalone block in the subtree disables the single-chunk short-circuit."""
    fixture = """# Parent

| A | B |
|---|---|
| 1 | 2 |

## One

One body.
"""
    document = MarkdownParser().parse(fixture, document_title="t.md")
    splitter = SubtreeSplitter(
        tokenizer=CharacterTokenizer(),
        **splitter_options(
            max_tokens=10000,  # well above subtree size
            merge_below_ratio=0.0,
            block_options=markdown_block_options(
                {"table": BaseParams(isolated=True)},
            ),
        ),
    )

    chunks = saw(splitter, document)

    # Standalone table forces split: not collapsed into one chunk.
    assert len(chunks) >= 2
    table_chunk = next(c for c in chunks if "| A |" in c.body)
    assert table_chunk.ancestor_headings == ()
    assert table_chunk.own_heading == (1, "Parent")
    assert not table_chunk.body.startswith("# Parent")


def test_incremental_subtree_splitter_merges_subtree_when_within_budget() -> None:
    """IncrementalSubtreeSplitter collapses a fitting subtree to one chunk."""
    fixture = """# Parent

Parent intro.

## One

One body.

## Two

Two body.
"""
    document = MarkdownParser().parse(fixture, document_title="t.md")
    splitter = IncrementalSubtreeSplitter(
        tokenizer=CharacterTokenizer(),
        **splitter_options(max_tokens=1000, merge_below_ratio=0.0),
    )

    chunks = saw(splitter, document)

    assert len(chunks) == 1
    assert chunks[0].ancestor_headings == ()
    assert chunks[0].own_heading == (1, "Parent")
    assert "Parent intro." in chunks[0].body
    assert "## One" in chunks[0].body
    assert "One body." in chunks[0].body
    assert "## Two" in chunks[0].body
    assert "Two body." in chunks[0].body
    # token_count is the authoritative full recount, estimated stays close.
    assert chunks[0].token_count > 0
    assert abs(chunks[0].token_count - chunks[0].estimated_token_count) <= 5


def test_incremental_subtree_splitter_does_not_merge_when_subtree_has_standalone() -> (
    None
):
    """Standalone block disables the incremental single-chunk short-circuit."""
    fixture = """# Parent

| A | B |
|---|---|
| 1 | 2 |

## One

One body.
"""
    document = MarkdownParser().parse(fixture, document_title="t.md")
    splitter = IncrementalSubtreeSplitter(
        tokenizer=CharacterTokenizer(),
        **splitter_options(
            max_tokens=10000,
            merge_below_ratio=0.0,
            block_options=markdown_block_options(
                {"table": BaseParams(isolated=True)},
            ),
        ),
    )

    chunks = saw(splitter, document)

    assert len(chunks) >= 2


def test_subtree_splitter_does_not_cross_top_level_sections() -> None:
    """Two top-level sections each collapse independently; not merged together.

    With ``max_tokens=200`` (ideal=160), the whole document exceeds the ideal
    budget so the root short-circuit fails and falls through to per-section
    splitting.  Each top-level section then independently collapses into one
    chunk (each well under 160 tokens).  The two sections are NOT merged
    together — there is no cross-sibling merging in SubtreeSplitter.
    """
    first_body = "Alpha beta gamma delta. " * 4  # ~100 chars
    second_body = "Echo foxtrot golf hotel. " * 4  # ~100 chars
    fixture = f"""# First

{first_body}

# Second

{second_body}
"""
    document = MarkdownParser().parse(fixture, document_title="t.md")
    splitter = SubtreeSplitter(
        tokenizer=CharacterTokenizer(),
        **splitter_options(max_tokens=200, merge_below_ratio=0.0),
    )

    chunks = saw(splitter, document)

    # Root short-circuit fails (total > ideal); each top-level section
    # collapses to its own chunk.
    assert len(chunks) == 2
    assert chunks[0].ancestor_headings == ()
    assert chunks[1].ancestor_headings == ()
    assert chunks[0].own_heading == (1, "First")
    assert chunks[1].own_heading == (1, "Second")
    assert not chunks[0].body.startswith("# First")
    assert not chunks[1].body.startswith("# Second")
    assert "Alpha beta" in chunks[0].body
    assert "Echo foxtrot" in chunks[1].body
    assert "Echo foxtrot" not in chunks[0].body


def test_subtree_vs_section_splitter_behavior() -> None:
    """`subtree` collapses a fitting subtree; `section` keeps per-heading."""
    fixture = """# Parent

Parent intro.

## One

One body.

## Two

Two body.
"""
    document = MarkdownParser().parse(fixture, document_title="t.md")

    subtree_splitter = SubtreeSplitter(
        tokenizer=CharacterTokenizer(),
        **splitter_options(max_tokens=1000, merge_below_ratio=0.0),
    )
    merged = saw(subtree_splitter, document)
    assert len(merged) == 1
    assert merged[0].ancestor_headings == ()
    assert merged[0].own_heading == (1, "Parent")
    assert "## One" in merged[0].body
    assert "## Two" in merged[0].body

    from lumberjack.splitter import ExactSectionSplitter

    section_splitter = ExactSectionSplitter(
        tokenizer=CharacterTokenizer(),
        **section_splitter_options(max_tokens=1000, merge_below_ratio=0.0),
    )
    per_section = saw(section_splitter, document)
    # section: three chunks, one per section, with external headings in metadata.
    assert len(per_section) == 3
    assert per_section[0].ancestor_headings == ()
    assert per_section[1].ancestor_headings == ((1, "Parent"),)
    assert per_section[2].ancestor_headings == ((1, "Parent"),)
    assert per_section[0].own_heading == (1, "Parent")
    assert per_section[1].own_heading == (2, "One")
    assert per_section[2].own_heading == (2, "Two")
    assert per_section[0].body == "Parent intro."
    assert per_section[1].body == "One body."
    assert per_section[2].body == "Two body."


def test_incremental_subtree_vs_section_splitter_behavior() -> None:
    """Incremental section (per-heading) behaves like its exact variant."""
    fixture = """# Parent

Parent intro.

## One

One body.

## Two

Two body.
"""
    document = MarkdownParser().parse(fixture, document_title="t.md")

    subtree_splitter = IncrementalSubtreeSplitter(
        tokenizer=CharacterTokenizer(),
        **splitter_options(max_tokens=1000, merge_below_ratio=0.0),
    )
    merged = saw(subtree_splitter, document)
    assert len(merged) == 1
    assert merged[0].ancestor_headings == ()
    assert merged[0].own_heading == (1, "Parent")

    from lumberjack.splitter.section import IncrementalSectionSplitter

    section_splitter = IncrementalSectionSplitter(
        tokenizer=CharacterTokenizer(),
        **section_splitter_options(max_tokens=1000, merge_below_ratio=0.0),
    )
    per_section = saw(section_splitter, document)
    assert len(per_section) == 3
    assert per_section[0].ancestor_headings == ()
    assert per_section[1].ancestor_headings == ((1, "Parent"),)
    assert per_section[2].ancestor_headings == ((1, "Parent"),)
    assert per_section[0].own_heading == (1, "Parent")
    assert per_section[1].own_heading == (2, "One")
    assert per_section[2].own_heading == (2, "Two")


def test_section_splitter_still_splits_standalone_blocks() -> None:
    """section splitter still routes standalone blocks through body splitting."""
    fixture = """# Parent

| A | B |
|---|---|
| 1 | 2 |

## One

One body.
"""
    document = MarkdownParser().parse(fixture, document_title="t.md")
    from lumberjack.splitter import ExactSectionSplitter

    splitter = ExactSectionSplitter(
        tokenizer=CharacterTokenizer(),
        **section_splitter_options(
            max_tokens=10000,
            merge_below_ratio=0.0,
            block_options=markdown_block_options(
                {"table": BaseParams(isolated=True)},
            ),
        ),
    )

    chunks = saw(splitter, document)

    # Standalone table forces its own chunk regardless of flat mode.
    assert len(chunks) >= 2
    assert any("| A |" in c.body for c in chunks)


def test_splitter_merge_below_ratio_defaults_to_0_125() -> None:
    from lumberjack.splitter import SectionSplitter

    for splitter_class in (SiblingSplitter, SectionSplitter):
        splitter = splitter_class(CharacterTokenizer())
        assert splitter.merge_below_ratio == 0.125


def test_splitter_merge_below_ratio_rejects_negative() -> None:
    import pytest

    with pytest.raises(ValueError, match="merge_below_ratio"):
        SiblingSplitter(CharacterTokenizer(), merge_below_ratio=-0.1)


def test_splitter_merge_below_ratio_rejects_one_or_above() -> None:
    import pytest

    with pytest.raises(ValueError, match="merge_below_ratio"):
        SiblingSplitter(CharacterTokenizer(), merge_below_ratio=1.0)
    with pytest.raises(ValueError, match="merge_below_ratio"):
        SiblingSplitter(CharacterTokenizer(), merge_below_ratio=1.5)


def test_splitter_has_no_merge_below_tokens_attribute() -> None:
    splitter = SiblingSplitter(CharacterTokenizer())
    assert not hasattr(splitter, "merge_below_tokens")
    assert splitter.merge_below_ratio == 0.125


def test_splitter_has_no_subtree_merge_attribute() -> None:
    assert not hasattr(SubtreeSplitter(CharacterTokenizer()), "subtree_merge")


def test_merge_below_ratio_threshold_derived_from_max_tokens() -> None:
    """merge_below_ratio = 0 禁用合并; > 0 且尾部 < 阈值时合并同一 heading 的尾部碎片.

    用与 ``test_merge_small_chunks_can_exceed_ideal_budget_up_to_max_tokens``
    相同的 fixture 验证 ratio 的控制作用.
    """
    document = MarkdownParser().parse(
        "# A\n\nalpha1\n\nbravo2",
        document_title="ideal-budget.md",
    )

    # ratio=0.0 -> 禁用合并
    no_merge = SiblingSplitter(
        tokenizer=CharacterTokenizer(),
        **splitter_options(
            max_tokens=30,
            ideal_max_tokens_ratio=0.5,
            merge_below_ratio=0.0,
        ),
    )
    chunks_no_merge = saw(no_merge, document)
    assert len(chunks_no_merge) == 2
    assert chunks_no_merge[0].body == "alpha1"
    assert chunks_no_merge[1].body == "bravo2"

    # ratio=0.967 -> 阈值=29; 尾部 "# A\n\nbravo2" (7 tokens) < 29 -> 合并
    merge = SiblingSplitter(
        tokenizer=CharacterTokenizer(),
        **splitter_options(
            max_tokens=30,
            ideal_max_tokens_ratio=0.5,
            merge_below_ratio=0.967,
        ),
    )
    chunks_merge = saw(merge, document)
    assert len(chunks_merge) == 1
    assert chunks_merge[0].body == "alpha1\n\nbravo2"
    assert 15 < chunks_merge[0].token_count <= 30


def test_section_splitter_registry_lookup() -> None:
    from lumberjack.splitter import (
        ExactSectionSplitter,
        IncrementalSectionSplitter,
    )

    assert isinstance(create_splitter("section"), IncrementalSectionSplitter)
    assert isinstance(create_splitter("exact-section"), ExactSectionSplitter)
    assert (
        create_splitter("incremental-section").__class__ is IncrementalSectionSplitter
    )


def test_section_splitters_share_one_topology_implementation() -> None:
    """Counting mode must not duplicate the per-section traversal algorithm."""
    from lumberjack.splitter import (
        ExactSectionSplitter,
        IncrementalSectionSplitter,
    )
    from lumberjack.splitter.topology.section import SectionTopologyMixin

    assert ExactSectionSplitter._split_section is SectionTopologyMixin._split_section
    assert (
        IncrementalSectionSplitter._split_section is SectionTopologyMixin._split_section
    )


def test_subtree_splitters_share_one_topology_implementation() -> None:
    """Counting mode must not duplicate subtree collapse and recursion."""
    from lumberjack.splitter import (
        ExactSubtreeSplitter,
        IncrementalSubtreeSplitter,
    )
    from lumberjack.splitter.topology.subtree import SubtreeTopologyMixin

    assert ExactSubtreeSplitter._split_section is SubtreeTopologyMixin._split_section
    assert (
        IncrementalSubtreeSplitter._split_section is SubtreeTopologyMixin._split_section
    )


def test_sibling_splitters_share_one_topology_implementation() -> None:
    """Counting mode must not duplicate sibling packing and recursion order."""
    from lumberjack.splitter import (
        ExactSiblingSplitter,
        IncrementalSiblingSplitter,
    )
    from lumberjack.splitter.topology.sibling import SiblingTopologyMixin

    assert ExactSiblingSplitter._split_section is SiblingTopologyMixin._split_section
    assert (
        IncrementalSiblingSplitter._split_section is SiblingTopologyMixin._split_section
    )


def test_section_splitter_does_not_subtree_collapse() -> None:
    """section 永远不合并整棵子树, 即使它很小."""
    from lumberjack.splitter import ExactSectionSplitter

    fixture = """# Parent

Parent intro.

## One

One body.

## Two

Two body.
"""
    document = MarkdownParser().parse(fixture, document_title="t.md")
    splitter = ExactSectionSplitter(
        tokenizer=CharacterTokenizer(),
        **section_splitter_options(max_tokens=10000, merge_below_ratio=0.0),
    )

    chunks = saw(splitter, document)

    # 即使整棵子树远小于预算, section 也不做 subtree-collapse.
    assert len(chunks) == 3


def test_section_splitters_merge_same_heading_text_tail_fragments() -> None:
    """section 自下而上整理 oversize text block 的同 heading 尾部碎片."""
    from lumberjack.splitter import (
        ExactSectionSplitter,
        IncrementalSectionSplitter,
    )

    # body 超过 ideal_max_tokens, 强制 oversize block 拆成 text_piece;
    # 最后一块低于 merge threshold 时只向同 heading 的前一块合并。
    body = "x " * 200  # ~400 tokens
    document = MarkdownParser().parse(f"# A\n\n{body}", document_title="t.md")

    for splitter_class in (ExactSectionSplitter, IncrementalSectionSplitter):
        common = {
            "max_tokens": 100,
            "ideal_max_tokens_ratio": 0.5,
            "block_options": markdown_block_options(),
        }
        unmerged_splitter = splitter_class(
            CharacterTokenizer(),
            **section_splitter_options(**common, merge_below_ratio=0.0),
        )
        merged_splitter = splitter_class(
            CharacterTokenizer(),
            **section_splitter_options(**common, merge_below_ratio=0.5),
        )
        unmerged = saw(unmerged_splitter, document)
        merged = saw(merged_splitter, document)

        assert len(unmerged) >= 2
        assert len(merged) == len(unmerged) - 1
        assert merged[-1].body == f"{unmerged[-2].body}\n\n{unmerged[-1].body}"
        assert merged[-1].token_count <= 100


def test_section_splitter_does_not_merge_non_text_block_pieces() -> None:
    """section 的尾部整理不合并 table 等非 paragraph chunk."""
    from lumberjack.splitter import ExactSectionSplitter

    markdown = """# Data

| Name | Value |
| ---- | ----- |
| Alpha | 100 |
| Beta | 200 |
| Gamma | 300 |
| Delta | 400 |
"""
    document = MarkdownParser().parse(markdown, document_title="table.md")
    common = {
        "max_tokens": 50,
        "ideal_max_tokens_ratio": 1,
        "block_options": markdown_block_options(
            {"table": BaseParams(isolated=True)},
        ),
    }

    unmerged_splitter = ExactSectionSplitter(
        CharacterTokenizer(),
        **section_splitter_options(**common, merge_below_ratio=0.0),
    )
    merging_splitter = ExactSectionSplitter(
        CharacterTokenizer(),
        **section_splitter_options(**common, merge_below_ratio=0.9),
    )
    unmerged = saw(unmerged_splitter, document)
    with_merging_enabled = saw(merging_splitter, document)

    assert len(unmerged) == 4
    assert [chunk.body for chunk in with_merging_enabled] == [
        chunk.body for chunk in unmerged
    ]
    assert all(chunk.chunk_type == "table" for chunk in with_merging_enabled)


def test_incremental_section_splitter_does_not_subtree_collapse() -> None:
    """incremental-section 同样不做 subtree-collapse."""
    from lumberjack.splitter.section import IncrementalSectionSplitter

    fixture = """# Parent

Parent intro.

## One

One body.

## Two

Two body.
"""
    document = MarkdownParser().parse(fixture, document_title="t.md")
    splitter = IncrementalSectionSplitter(
        tokenizer=CharacterTokenizer(),
        **section_splitter_options(max_tokens=10000, merge_below_ratio=0.0),
    )

    chunks = saw(splitter, document)

    assert len(chunks) == 3


def test_refenced_code_pieces_outlive_inner_backtick_runs() -> None:
    # An oversized fence whose content itself contains ``` lines must be
    # re-fenced with a longer marker, otherwise the inner run closes the
    # wrapper early and corrupts the chunk's Markdown structure.
    source = (
        "# Guide\n\n````md\n"
        + "filler line\n" * 40
        + "```\ncode sample\n```\n"
        + "trailer line\n" * 20
        + "````\n"
    )
    document = MarkdownParser().parse(source, document_title="nested-fences.md")

    def _blocks(node):
        yield from node.blocks
        for child in node.children:
            yield from _blocks(child)

    literal = next(
        block.attrs["literal"]
        for block in _blocks(document.root)
        if block.attrs.get("literal")
    )
    splitter = SiblingSplitter(
        tokenizer=CharacterTokenizer(),
        **splitter_options(
            max_tokens=60,
            ideal_max_tokens_ratio=1,
            merge_below_ratio=0.0,
            block_options={"code_fence": BaseParams()},
        ),
    )

    chunks = saw(splitter, document)
    assert len(chunks) > 1

    import re as _re

    inner_pieces: list[str] = []
    for chunk in chunks:
        lines = chunk.body.splitlines()
        if not lines or lines[0][:1] not in ("`", "~"):
            continue
        marker = lines[0][0]
        open_len = len(lines[0]) - len(lines[0].lstrip(marker))
        close_len = len(lines[-1]) - len(lines[-1].lstrip(marker))
        assert close_len == open_len >= 3
        inner = "\n".join(lines[1:-1])
        longest = max(
            (len(run) for run in _re.findall(_re.escape(marker) + "+", inner)),
            default=0,
        )
        assert open_len > longest, chunk.body
        inner_pieces.append(inner)

    assert "\n".join(inner_pieces) == literal


def test_sentence_fallback_reaches_cjk_and_reassembles_exactly() -> None:
    from lumberjack._internal.block_splitter import BlockSplitter

    splitter = BlockSplitter(CharacterTokenizer(), max_tokens=20, block_options={})
    cjk = "第一句内容这里。第二句内容那里。第三句结束。" * 3
    pieces = splitter.split_text(cjk, max_tokens=15)
    assert len(pieces) > 1
    assert "".join(text for text, _ in pieces) == cjk

    spaced = "  ".join(["First one.", "Second one.", "Third one."] * 3)
    pieces = splitter.split_text(spaced, max_tokens=25)
    assert "".join(text for text, _ in pieces) == spaced


def test_unsplittable_oversized_blocks_are_marked_protected() -> None:
    from lumberjack import Document
    from lumberjack._internal.pipeline import PipelineOptions, execute_pipeline
    from lumberjack.block import BlockConfig, BlockKind

    source = "# T\n\n```python\n" + "x = 1  # " + "v" * 400 + "\n" * 5 + "```\n"
    for splitter_name in ("section", "exact-section"):
        result, _ = execute_pipeline(
            Document(source, format="markdown"),
            PipelineOptions(
                max_tokens=40,
                splitter=splitter_name,
                block_options=(BlockConfig(BlockKind.CODE_FENCE, split=False),),
            ),
        )
        oversized = [c for c in result.chunks if c.token_count > 40]
        assert oversized, splitter_name
        assert all(c.protected and c.chunk_type == "code_fence" for c in oversized), (
            splitter_name
        )
