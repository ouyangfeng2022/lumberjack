"""Built-in format names, input kinds, and filename extensions."""

from __future__ import annotations

from pathlib import Path
from typing import Literal, TypeAlias, get_args

CodeLanguage: TypeAlias = Literal[
    "python",
    "javascript",
    "typescript",
    "tsx",
    "bash",
    "c",
    "cpp",
    "csharp",
    "go",
    "java",
    "kotlin",
    "lua",
    "php",
    "ruby",
    "rust",
    "swift",
    "zig",
]

# Keep the published order of input_format in both OpenAPI request types.
_MarkupFormat: TypeAlias = Literal["markdown", "html"]
_RecordFormat: TypeAlias = Literal[
    "text", "log", "csv", "tsv", "json", "jsonl", "xml", "yaml"
]
_SourceFormat: TypeAlias = Literal["sql", CodeLanguage, "notebook"]
TextFormat: TypeAlias = Literal[_MarkupFormat, _RecordFormat, "toml", _SourceFormat]
DetectedFormat: TypeAlias = Literal[
    _MarkupFormat,
    "docx",
    "pdf",
    "epub",
    "pptx",
    "ppt",
    "odp",
    "eml",
    "msg",
    "mbox",
    _RecordFormat,
    "xlsx",
    "toml",
    "sqlite",
    _SourceFormat,
]
InputFormat: TypeAlias = Literal["auto", DetectedFormat]

SUPPORTED_FORMATS: frozenset[InputFormat] = frozenset(get_args(InputFormat))
TEXT_FORMATS: frozenset[TextFormat] = frozenset(get_args(TextFormat))
BINARY_FORMATS: frozenset[DetectedFormat] = (
    frozenset(get_args(DetectedFormat)) - TEXT_FORMATS
)

# The first extension is used when generating a filename for pasted text.
FORMAT_EXTENSIONS: dict[DetectedFormat, tuple[str, ...]] = {
    "markdown": ("md", "markdown"),
    "html": ("html", "htm"),
    "text": ("txt", "text"),
    "log": ("log",),
    "csv": ("csv",),
    "tsv": ("tsv",),
    "json": ("json",),
    "jsonl": ("jsonl", "ndjson"),
    "xml": ("xml",),
    "yaml": ("yaml", "yml"),
    "toml": ("toml",),
    "sql": ("sql",),
    "python": ("py",),
    "javascript": ("js", "mjs", "cjs"),
    "typescript": ("ts",),
    "tsx": ("tsx",),
    "bash": ("sh", "bash"),
    "c": ("c", "h"),
    "cpp": ("cpp", "cc", "cxx", "hpp"),
    "csharp": ("cs",),
    "go": ("go",),
    "java": ("java",),
    "kotlin": ("kt", "kts"),
    "lua": ("lua",),
    "php": ("php",),
    "ruby": ("rb",),
    "rust": ("rs",),
    "swift": ("swift",),
    "zig": ("zig",),
    "notebook": ("ipynb",),
    "docx": ("docx",),
    "pdf": ("pdf",),
    "epub": ("epub",),
    "pptx": ("pptx",),
    "ppt": ("ppt",),
    "odp": ("odp",),
    "eml": ("eml",),
    "msg": ("msg",),
    "mbox": ("mbox",),
    "xlsx": ("xlsx",),
    "sqlite": ("sqlite", "sqlite3", "db"),
}

_SUFFIX_FORMATS = {
    f".{extension}": fmt
    for fmt, extensions in FORMAT_EXTENSIONS.items()
    for extension in extensions
}


def format_from_suffix(path: str | Path | None) -> DetectedFormat | None:
    """Return None for an unknown suffix so the caller can decide how to proceed."""
    if path is None:
        return None
    return _SUFFIX_FORMATS.get(Path(path).suffix.lower())


def has_known_suffix(filename: str) -> bool:
    """True when the filename's suffix maps to a supported input format."""
    return format_from_suffix(filename) is not None


def detect_format_from_filename(
    filename: str, requested: InputFormat = "auto"
) -> DetectedFormat:
    """CLI and Web honor explicit overrides and otherwise fall back to Markdown."""
    if requested != "auto":
        return requested
    return format_from_suffix(filename) or "markdown"
