"""File dispatch and trace contracts shared by the CLI and HTTP adapters."""

from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any, cast, get_args

import pytest
from fastapi import FastAPI

from lumberjack._internal.formats import TEXT_FORMATS
from lumberjack.cli import main
from lumberjack.models import InputFormat
from lumberjack.web import create_app
from lumberjack.web.routes import router
from tests.web.test_web import ASGITestClient


def test_openapi_input_formats_follow_the_public_format_order() -> None:
    app = FastAPI()
    app.include_router(router)
    schema = app.openapi()

    def input_format(path: str, media_type: str) -> dict[str, Any]:
        content = schema["paths"][path]["post"]["requestBody"]["content"]
        model = content[media_type]["schema"]["$ref"].split("/")[-1]
        return schema["components"]["schemas"][model]["properties"]["input_format"]

    formats = list(get_args(InputFormat))
    upload = input_format("/split/file", "multipart/form-data")
    text = input_format("/split/text", "application/json")
    assert upload["enum"] == formats
    assert upload["default"] == "auto"
    assert text["enum"] == [name for name in formats if name in TEXT_FORMATS]
    assert text["default"] == "markdown"


@pytest.mark.parametrize(
    ("filename", "requested", "resolved"),
    [("guide.unknown", "auto", "markdown"), ("guide.md", "html", "html")],
)
def test_file_dispatch_and_trace_input(
    tmp_path: Path, capsys, monkeypatch, filename: str, requested: str, resolved: str
) -> None:
    # Unknown extensions use Markdown here even when AutoParser would sniff HTML.
    text = "<h1>Guide</h1><p>Body</p>"
    path = tmp_path / filename
    path.write_bytes(text.encode("utf-8-sig"))
    expected_body = text if resolved == "markdown" else "Body"

    def cli(*flags: str) -> dict[str, Any]:
        monkeypatch.setattr(
            sys, "argv", ["lumber", str(path), "--input-format", requested, *flags]
        )
        main()
        return json.loads(capsys.readouterr().out)

    traced = cli("--trace-stage", "input")
    assert traced["result"] == cli()
    assert traced["result"]["chunks"][0]["body"] == expected_body
    assert traced["trace"]["input"]["source"] == str(path)
    assert traced["trace"]["input"]["format"] == resolved

    client = ASGITestClient(cast(Any, create_app(serve_static=False)))

    def upload(**options: str) -> dict[str, Any]:
        response = client.post(
            "/lumber/api/split/file",
            files={"file": (filename, path.read_bytes())},
            data={"input_format": requested, **options},
        )
        assert response.status_code == 200
        return response.json()

    plain = upload()
    traced = upload(trace_stages="input")
    assert plain == {**traced, "trace": None}
    assert plain["chunks"][0]["body"] == expected_body
    assert traced["trace"]["input"] == {
        "source": text,
        "format": resolved,
        "document_title": filename,
        "metadata_overrides": {},
        "source_path": filename,
    }
