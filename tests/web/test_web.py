from __future__ import annotations

import io
from typing import Any, cast

import anyio
import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient, Response

import lumberjack.web.routes as web_routes
from lumberjack.models import DocTree, Document, SectionNode, SplitResult
from lumberjack.tokenizer import ApproxByteTokenizer, TiktokenTokenizer
from lumberjack.web import create_app


class ASGITestClient:
    """Small synchronous facade over HTTPX's in-process ASGI transport.

    Starlette's synchronous ``TestClient`` uses an AnyIO blocking portal and can
    deadlock in otherwise supported local environments. Exercising the ASGI
    app directly keeps these tests on a single event loop while preserving the
    existing request/response assertions.
    """

    def __init__(self, app: FastAPI) -> None:
        self.app = app

    def post(self, path: str, **kwargs: Any) -> Response:
        async def request() -> Response:
            transport = ASGITransport(app=self.app)
            async with AsyncClient(
                transport=transport,
                base_url="http://testserver",
                timeout=10.0,
            ) as client:
                with anyio.fail_after(10):
                    return await client.post(path, **kwargs)

        return anyio.run(request)


@pytest.fixture
def client() -> ASGITestClient:
    return ASGITestClient(cast(Any, create_app(serve_static=False)))


SIMPLE_MD = "# Hello\n\nThis is a test paragraph.\n\n## Section\n\nAnother paragraph."


def test_split_with_text(client: ASGITestClient) -> None:
    response = client.post(
        "/lumber/api/split/text",
        json={"text": SIMPLE_MD, "max_tokens": 500},
    )
    assert response.status_code == 200
    body = response.json()
    assert body["document"] == "Hello"
    assert body["metadata"] == {}
    assert body["reference_definitions"] == {}
    assert body["chunk_count"] >= 1
    assert len(body["chunks"]) == body["chunk_count"]
    chunk = body["chunks"][0]
    assert "chunk_id" in chunk
    assert "body" in chunk
    assert "token_count" in chunk
    assert "estimated_token_count" in chunk
    assert "ancestor_headings" in chunk


def test_split_text_accepts_jsonl_with_record_splitter(client: ASGITestClient) -> None:
    response = client.post(
        "/lumber/api/split/text",
        json={
            "text": '{"name": "Ada"}\n{"name": "Grace"}',
            "input_format": "jsonl",
            "splitter": "record",
            "max_tokens": 100,
        },
    )

    assert response.status_code == 200
    chunk = response.json()["chunks"][0]
    assert chunk["chunk_type"] == "record"
    assert [location["json_path"] for location in chunk["source_locations"]] == [
        "$[0]",
        "$[1]",
    ]


def test_split_text_accepts_json_with_record_splitter(client: ASGITestClient) -> None:
    response = client.post(
        "/lumber/api/split/text",
        json={
            "text": '{"service": {"port": 8080}}',
            "input_format": "json",
            "splitter": "record",
            "max_tokens": 100,
        },
    )

    assert response.status_code == 200
    assert response.json()["chunks"][0]["source_locations"][0]["json_path"] == (
        '$["service"]["port"]'
    )


def test_split_text_accepts_registered_code_format(client: ASGITestClient) -> None:
    response = client.post(
        "/lumber/api/split/text",
        json={
            "text": "func Run() {}",
            "input_format": "go",
            "splitter": "record",
            "max_tokens": 100,
        },
    )

    assert response.status_code == 200
    assert response.json()["chunks"][0]["chunk_type"] == "record"


def test_split_text_includes_only_requested_bounded_trace_stages(
    client: ASGITestClient,
) -> None:
    response = client.post(
        "/lumber/api/split/text",
        json={"text": SIMPLE_MD, "trace_stages": ["diagnostics"]},
    )

    assert response.status_code == 200
    assert response.json()["trace"] == {"diagnostics": []}


def test_split_text_rejects_trace_above_response_limit(client: ASGITestClient) -> None:
    response = client.post(
        "/lumber/api/split/text",
        json={"text": SIMPLE_MD, "trace_stages": ["document"], "trace_max_bytes": 1},
    )

    assert response.status_code == 400
    assert "response limit" in response.json()["detail"]


def test_split_text_accepts_html_format(client: ASGITestClient) -> None:
    response = client.post(
        "/lumber/api/split/text",
        json={
            "text": "<html><body><h1>Guide</h1><p>Intro</p></body></html>",
            "input_format": "html",
            "max_tokens": 500,
        },
    )

    assert response.status_code == 200
    body = response.json()
    assert body["document"] == "Guide"
    assert body["chunks"][0]["own_heading"] == [1, "Guide"]
    assert body["chunks"][0]["body"] == "Intro"


def test_split_with_file(client: ASGITestClient) -> None:
    md_file = io.BytesIO(SIMPLE_MD.encode("utf-8"))
    response = client.post(
        "/lumber/api/split/file",
        files={"file": ("guide.md", md_file, "text/markdown")},
        data={"max_tokens": "500"},
    )
    assert response.status_code == 200
    body = response.json()
    assert body["document"] == "guide.md"
    assert body["chunk_count"] >= 1


def test_split_file_passes_pdf_bytes_to_the_pipeline(
    client: ASGITestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    def split_pdf(document: Document, **_kwargs: object) -> tuple[SplitResult, None]:
        assert document.source == b"%PDF-1.7\n"
        assert document.format == "pdf"
        return SplitResult(
            document=DocTree(title="report.pdf", source="", root=SectionNode(0, "")),
            chunks=[],
        ), None

    monkeypatch.setattr(web_routes, "execute_pipeline", split_pdf)
    response = client.post(
        "/lumber/api/split/file",
        files={"file": ("report.pdf", io.BytesIO(b"%PDF-1.7\n"), "application/pdf")},
    )

    assert response.status_code == 200


@pytest.mark.parametrize(
    "format",
    ["epub", "pptx", "ppt", "odp", "eml", "msg", "mbox"],
)
def test_split_file_passes_new_formats_as_bytes(
    client: ASGITestClient, monkeypatch: pytest.MonkeyPatch, format: str
) -> None:
    def split_format(document: Document, **_kwargs: object) -> tuple[SplitResult, None]:
        assert document.source == b"example"
        assert document.format == format
        return SplitResult(
            document=DocTree(
                title=f"example.{format}", source="", root=SectionNode(0, "")
            ),
            chunks=[],
        ), None

    monkeypatch.setattr(web_routes, "execute_pipeline", split_format)
    response = client.post(
        "/lumber/api/split/file",
        files={"file": (f"example.{format}", io.BytesIO(b"example"))},
        data={"input_format": format},
    )
    assert response.status_code == 200


def test_split_text_accepts_heading_sensitive_false(client: ASGITestClient) -> None:
    response = client.post(
        "/lumber/api/split/text",
        json={
            "text": "# Parent\n\nIntro.",
            "max_tokens": 500,
            "heading_sensitive": False,
        },
    )

    assert response.status_code == 200
    chunk = response.json()["chunks"][0]
    assert chunk["ancestor_headings"] == []
    assert chunk["own_heading"] == [1, "Parent"]
    assert chunk["body"] == "Intro."


def test_split_text_serializes_merged_siblings_without_own_heading(
    client: ASGITestClient,
) -> None:
    response = client.post(
        "/lumber/api/split/text",
        json={
            "text": "# First\n\nOne.\n\n# Second\n\nTwo.",
            "max_tokens": 500,
            "splitter": "sibling",
        },
    )

    assert response.status_code == 200
    body = response.json()
    assert body["chunk_count"] == 1
    chunk = body["chunks"][0]
    assert chunk["ancestor_headings"] == []
    assert chunk["own_heading"] is None
    assert chunk["body"] == "# First\n\nOne.\n\n# Second\n\nTwo."


def test_split_file_accepts_heading_sensitive_false(client: ASGITestClient) -> None:
    md_file = io.BytesIO(b"# Parent\n\nIntro.")
    response = client.post(
        "/lumber/api/split/file",
        files={"file": ("guide.md", md_file, "text/markdown")},
        data={"max_tokens": "500", "heading_sensitive": "false"},
    )

    assert response.status_code == 200
    chunk = response.json()["chunks"][0]
    assert chunk["ancestor_headings"] == []
    assert chunk["own_heading"] == [1, "Parent"]
    assert chunk["body"] == "Intro."


def test_split_text_accepts_max_heading_level(client: ASGITestClient) -> None:
    response = client.post(
        "/lumber/api/split/text",
        json={
            "text": "# Parent\n\n## Child\n\n### Detail\n\nBody.",
            "max_tokens": 500,
            "max_heading_level": 2,
        },
    )

    assert response.status_code == 200
    chunk = response.json()["chunks"][0]
    assert chunk["ancestor_headings"] == [[1, "Parent"]]
    assert chunk["own_heading"] == [2, "Child"]
    assert chunk["section_level"] == 2
    assert "### Detail" in chunk["body"]


def test_split_file_accepts_max_heading_level(client: ASGITestClient) -> None:
    md_file = io.BytesIO(b"# Parent\n\n## Child\n\n### Detail\n\nBody.")
    response = client.post(
        "/lumber/api/split/file",
        files={"file": ("guide.md", md_file, "text/markdown")},
        data={"max_tokens": "500", "max_heading_level": "2"},
    )

    assert response.status_code == 200
    chunk = response.json()["chunks"][0]
    assert chunk["ancestor_headings"] == [[1, "Parent"]]
    assert chunk["own_heading"] == [2, "Child"]
    assert chunk["section_level"] == 2
    assert "### Detail" in chunk["body"]


def test_split_with_html_file_auto_detects_format(client: ASGITestClient) -> None:
    html_file = io.BytesIO(b"<html><body><h1>Guide</h1><p>Intro</p></body></html>")
    response = client.post(
        "/lumber/api/split/file",
        files={"file": ("guide.html", html_file, "text/html")},
        data={"max_tokens": "500"},
    )

    assert response.status_code == 200
    body = response.json()
    assert body["document"] == "guide.html"
    assert body["chunks"][0]["own_heading"] == [1, "Guide"]
    assert body["chunks"][0]["body"] == "Intro"


def test_split_no_input(client: ASGITestClient) -> None:
    response = client.post("/lumber/api/split/text", json={})
    assert response.status_code == 422
    body = response.json()
    assert "detail" in body


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("max_tokens", 0),
        ("ideal_max_tokens_ratio", 0),
        ("ideal_max_tokens_ratio", 1.1),
        ("merge_below_ratio", -0.1),
        ("merge_below_ratio", 1),
        ("max_heading_level", -1),
    ],
)
def test_split_text_rejects_invalid_budget_options(
    client: ASGITestClient,
    field: str,
    value: int | float,
) -> None:
    response = client.post(
        "/lumber/api/split/text",
        json={"text": "Body", field: value},
    )

    assert response.status_code == 422


def test_split_file_rejects_invalid_utf8_as_client_error(
    client: ASGITestClient,
) -> None:
    response = client.post(
        "/lumber/api/split/file",
        files={"file": ("bad.md", io.BytesIO(b"\xff"), "text/markdown")},
    )

    assert response.status_code == 400


def test_split_hides_unexpected_internal_error_details(
    client: ASGITestClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def fail(*args, **kwargs):
        del args, kwargs
        raise RuntimeError("private implementation detail")

    monkeypatch.setattr(web_routes, "execute_pipeline", fail)
    response = client.post(
        "/lumber/api/split/text",
        json={"text": "Body"},
    )

    assert response.status_code == 500
    assert response.json()["detail"] == "Internal split pipeline error"


def test_split_file_keeps_title_when_no_chunks(client: ASGITestClient) -> None:
    response = client.post(
        "/lumber/api/split/file",
        files={"file": ("empty.md", io.BytesIO(b""), "text/markdown")},
    )

    assert response.status_code == 200
    assert response.json()["document"] == "empty.md"
    assert response.json()["chunks"] == []


def test_split_text_returns_document_metadata_and_references(
    client: ASGITestClient,
) -> None:
    response = client.post(
        "/lumber/api/split/text",
        json={"text": "---\nauthor: Ada\n---\n\n# Guide\n\n[ref]: /target"},
    )

    assert response.status_code == 200
    body = response.json()
    assert body["metadata"]["author"] == "Ada"
    assert body["reference_definitions"] == {
        "ref": {"destination": "/target", "title": ""}
    }


def test_split_with_options(client: ASGITestClient) -> None:
    response = client.post(
        "/lumber/api/split/text",
        json={
            "text": SIMPLE_MD,
            "max_tokens": 100,
            "ideal_max_tokens_ratio": 0.8,
            "merge_below_ratio": 0.0,
            "block_configs": {"paragraph": {"isolated": False}},
            "tokenizer": "approx",
        },
    )
    assert response.status_code == 200
    body = response.json()
    assert body["chunk_count"] >= 1


def test_split_ignores_legacy_render_common_headings_form_field(
    client: ASGITestClient,
) -> None:
    response = client.post(
        "/lumber/api/split/text",
        json={
            "text": "# Parent\n\n## Child\n\nChild body.",
            "max_tokens": 500,
            "render_common_headings": False,
        },
    )

    assert response.status_code == 200
    chunk = response.json()["chunks"][0]
    assert chunk["ancestor_headings"] == [[1, "Parent"]]
    assert chunk["own_heading"] == [2, "Child"]
    assert chunk["body"] == "Child body."


def test_unprefixed_api_path_is_not_registered(client: ASGITestClient) -> None:
    response = client.post("/api/split/text", json={"text": SIMPLE_MD})
    # 405 when the static SPA catch-all is mounted, 404 in API-only mode.
    # Both confirm the route itself is not registered as a valid endpoint.
    assert response.status_code in (404, 405)


def test_legacy_combined_split_path_is_not_registered(client: ASGITestClient) -> None:
    response = client.post("/lumber/api/split", data={"text": SIMPLE_MD})
    # 405 when the static SPA catch-all is mounted, 404 in API-only mode.
    # Both confirm the route itself is not registered as a valid endpoint.
    assert response.status_code in (404, 405)


def test_split_with_block_configs(client: ASGITestClient) -> None:
    md = "# Doc\n\nIntro.\n\n| A |\n|---|\n| 1 |\n\nOutro."
    response = client.post(
        "/lumber/api/split/text",
        json={
            "text": md,
            "max_tokens": 500,
            "block_configs": {"table": {"isolated": True}},
        },
    )
    assert response.status_code == 200
    body = response.json()
    table_chunks = [c for c in body["chunks"] if c["chunk_type"] == "table"]
    assert len(table_chunks) == 1
    assert "| A |" in table_chunks[0]["body"]
    assert "Intro." not in table_chunks[0]["body"]


def test_split_rejects_invalid_block_params_field(client: ASGITestClient) -> None:
    response = client.post(
        "/lumber/api/split/text",
        json={
            "text": "# Doc\n\n| A |\n|---|\n| 1 |",
            "block_configs": {
                "table": {"isolate": True, "split": True, "max_tokens": 500}
            },
        },
    )

    assert response.status_code == 400
    assert "isolated" in response.json()["detail"]


def test_split_with_table_block_params(client: ASGITestClient) -> None:
    md = """| Name | Value |
| ---- | ----- |
| Alpha | 100 |
| Beta | 200 |
| Gamma | 300 |
| Delta | 400 |
"""
    response = client.post(
        "/lumber/api/split/text",
        json={
            "text": md,
            "max_tokens": 5,
            "ideal_max_tokens_ratio": 1,
            "merge_below_ratio": 0.0,
            "block_configs": {"table": {"repeat_header": False}},
        },
    )

    assert response.status_code == 200
    chunks = response.json()["chunks"]
    assert len(chunks) == 4
    assert "| Name | Value |" in chunks[0]["body"]
    assert all("| Name | Value |" not in chunk["body"] for chunk in chunks[1:])


def test_split_rejects_unknown_table_params_field(client: ASGITestClient) -> None:
    response = client.post(
        "/lumber/api/split/text",
        json={
            "text": "| A |\n|---|\n| 1 |",
            "block_configs": {"table": {"repeat_headers": False}},
        },
    )

    assert response.status_code == 400
    assert "repeat_header" in response.json()["detail"]


def test_split_rejects_table_specific_field_for_non_table_kind(
    client: ASGITestClient,
) -> None:
    response = client.post(
        "/lumber/api/split/text",
        json={
            "text": "Paragraph.",
            "block_configs": {"paragraph": {"repeat_header": False}},
        },
    )

    assert response.status_code == 400
    assert "repeat_header" in response.json()["detail"]


def test_split_block_configs_default_applies_when_field_not_sent(
    client: ASGITestClient,
) -> None:
    """Default block_configs (all DEFAULT, allow merge) applies when field is absent."""
    md = "# Doc\n\nIntro.\n\n| A |\n|---|\n| 1 |\n\nOutro."
    response = client.post(
        "/lumber/api/split/text",
        json={
            "text": md,
            "max_tokens": 500,
        },
    )
    assert response.status_code == 200
    body = response.json()
    # With default DEFAULT policy, table can merge with adjacent content
    # So all content should be in one chunk
    assert body["chunk_count"] == 1


def test_split_text_with_approx(client: ASGITestClient) -> None:
    """The /split/text endpoint works with the approx (exact) tokenizer."""
    payload = {
        "text": "# T\n\nbody text here\n",
        "input_format": "markdown",
        "tokenizer": "approx",
    }
    response = client.post("/lumber/api/split/text", json=payload)
    assert response.status_code == 200
    data = response.json()
    assert data["chunk_count"] >= 1
    chunk = data["chunks"][0]
    assert chunk["token_count"] == (
        chunk["headings_token_count"]
        + ApproxByteTokenizer().count("\n\n")
        + chunk["body_token_count"]
    )


def test_split_text_with_tiktoken(
    client: ASGITestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    class Encoding:
        def encode(self, text: str) -> list[int]:
            return list(text.encode("utf-8"))

    import tiktoken

    monkeypatch.setattr(tiktoken, "encoding_for_model", lambda _model: Encoding())
    payload = {
        "text": "# T\n\nThe quick brown fox jumps over the lazy dog "
        "repeatedly every single day without fail.\n",
        "input_format": "markdown",
        "tokenizer": "tiktoken",
    }
    response = client.post("/lumber/api/split/text", json=payload)
    assert response.status_code == 200
    chunk = response.json()["chunks"][0]
    assert chunk["token_count"] > 0
    assert chunk["token_count"] == (
        chunk["headings_token_count"]
        + TiktokenTokenizer().count("\n\n")
        + chunk["body_token_count"]
    )


def test_split_file_with_approx(client: ASGITestClient) -> None:
    response = client.post(
        "/lumber/api/split/file",
        data={
            "input_format": "markdown",
            "tokenizer": "approx",
        },
        files={"file": ("doc.md", io.BytesIO(b"# T\n\nbody\n"), "text/markdown")},
    )
    assert response.status_code == 200
    chunk = response.json()["chunks"][0]
    assert chunk["token_count"] == (
        chunk["headings_token_count"]
        + ApproxByteTokenizer().count("\n\n")
        + chunk["body_token_count"]
    )
