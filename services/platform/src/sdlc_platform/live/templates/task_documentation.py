"""Trusted pilot AC-8 checks; copied into the candidate before independent test authoring."""

import json
import re
import shlex
from pathlib import Path

from fastapi.testclient import TestClient
from task_tracker.main import app


def resolve(document, schema):
    if "$ref" in schema:
        for part in schema["$ref"].removeprefix("#/").split("/"):
            document = document[part]
        return document
    return schema


def test_task_openapi_contract():
    with TestClient(app) as client:
        response = client.get("/openapi.json")
    assert response.status_code == 200
    document = response.json()
    operation = document["paths"]["/tasks"]["post"]
    request = resolve(document, operation["requestBody"]["content"]["application/json"]["schema"])
    assert "title" in request["required"]
    assert request["properties"]["title"]["type"] == "string"
    title_docs = json.dumps(
        {"title": request["properties"]["title"], "description": operation.get("description", "")}
    ).lower()
    assert "120" in title_docs and "unicode" in title_docs
    assert "trim" in title_docs and "internal" in title_docs and "preserv" in title_docs
    responses = operation["responses"]
    success = resolve(document, responses["201"]["content"]["application/json"]["schema"])
    assert {"id", "title", "status"} <= success["properties"].keys()
    for code in ("422", "503"):
        error = responses[code]
        assert error.get("description", "").strip()
        content = error["content"]["application/json"]
        assert content.get("schema") or content.get("example") or content.get("examples")
    # FastAPI's standard HTTPValidationError does not require `detail` in its schema.
    validation = resolve(document, responses["422"]["content"]["application/json"]["schema"])
    assert "detail" in validation["properties"]


def test_readme_has_valid_task_request_and_storage_limits():
    raw = Path("README.md").read_text(encoding="utf-8")
    prose = " ".join(raw.lower().replace("`", "").split())
    assert "post /tasks" in prose
    examples = []
    for block in re.findall(r"```[^\n]*\n(.*?)```", raw, flags=re.DOTALL):
        try:
            payload = json.loads(block)
        except ValueError:
            payload = None
        if isinstance(payload, dict) and set(payload) == {"title"}:
            examples.append(payload)
        if "curl" not in block or "/tasks" not in block:
            continue
        words = shlex.split(block.replace("\\\n", " "), comments=True)
        if not any("/tasks" in word for word in words):
            continue
        for index, word in enumerate(words[:-1]):
            if word in {"-d", "--data", "--data-raw", "--data-binary", "--json"}:
                payload = json.loads(words[index + 1])
                if isinstance(payload, dict) and set(payload) == {"title"}:
                    examples.append(payload)
    assert any(isinstance(p["title"], str) and 1 <= len(p["title"].strip()) <= 120 for p in examples)
    assert any(term in prose for term in ("in-memory", "in memory", "volatile"))
    assert "restart" in prose
    assert any(term in prose for term in ("lost", "lose", "clear", "discard", "not persist"))
    assert "1000" in prose.replace(",", "")
