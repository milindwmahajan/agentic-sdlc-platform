import math
import os
from concurrent.futures import ThreadPoolExecutor

import pytest
from sdlc_platform import embeddings, retrieval
from sdlc_platform.live.policy import GateError
from sdlc_platform.storage import connection, migrate

SHA = "a" * 40
FILES = {
    "README.md": "# Task system\nCreate and manage tasks.",
    "src/app.py": "class Tasks:\n    def create(self, title):\n        return title\n",
}


def test_deterministic_vectors_and_symbols():
    assert retrieval.vector("tasks") == retrieval.vector("tasks")
    assert math.isclose(sum(v * v for v in retrieval.vector("tasks create")), 1)
    assert any(row[1] == "Tasks.create" for row in retrieval.chunks(FILES))
    assert retrieval.vector("") == [0] * 128


def test_paid_embeddings_default_off(monkeypatch):
    monkeypatch.delenv("SDLC_PAID_EMBEDDINGS", raising=False)
    monkeypatch.setattr(
        embeddings, "connection", lambda: pytest.fail("No database or external call permitted")
    )
    assert embeddings.cached_vectors(["example"]) is None


@pytest.fixture
def database(monkeypatch):
    url = os.environ.get("TICKET_TEST_DATABASE_URL")
    if not url:
        pytest.skip("Disposable PostgreSQL required")
    monkeypatch.setenv("DATABASE_URL", url)
    monkeypatch.delenv("SDLC_PAID_EMBEDDINGS", raising=False)
    migrate()
    with connection() as conn:
        conn.execute("TRUNCATE context_chunks,context_indexes,embedding_requests")


def test_commit_and_repository_isolation(database):
    retrieval.index("team/one", SHA, FILES)
    retrieval.index("team/two", SHA, {"README.md": "Private other repository"})
    retrieval.index("team/one", "b" * 40, {"README.md": "New version"})
    hits = retrieval.search("team/one", SHA, FILES, "create", path="src/app.py", symbol="Tasks.create")
    assert len(hits) == 1
    assert hits[0]["commit_sha"] == SHA and "return title" in hits[0]["content"]
    assert not retrieval.search("team/one", SHA, FILES, "create", symbol="Unknown")
    with pytest.raises(GateError, match="snapshot"):
        retrieval.search("team/one", SHA, {"README.md": "Changed"}, "create")
    with pytest.raises(GateError, match="changed"):
        retrieval.index("team/one", SHA, {"README.md": "Changed"})


def test_concurrent_index_is_atomic_and_idempotent(database):
    with ThreadPoolExecutor(max_workers=4) as pool:
        list(pool.map(lambda _: retrieval.index("team/one", SHA, FILES), range(4)))
    with connection() as conn:
        assert conn.execute("SELECT count(*) FROM context_indexes").fetchone()[0] == 1
        assert conn.execute("SELECT count(*) FROM context_chunks").fetchone()[0] == len(
            retrieval.chunks(FILES)
        )


def test_retrieval_preserves_changes_and_marks_workspace(database):
    context = {
        "retrieval_enabled": True,
        "profile": {"repository": "team/one"},
        "base": {"sha": SHA},
        "files": FILES,
        "requirement": "create tasks",
        "criteria": ["Return title"],
    }
    changed = {**FILES, "src/new.py": "VALUE = 1"}
    source, provenance = retrieval.context_source(context, changed)
    assert source["src/new.py"] == "VALUE = 1"
    assert provenance["uncommitted_paths"] == ["src/new.py"]
    assert provenance["commit_sha"] == SHA


def test_invalid_identity_and_paths():
    with pytest.raises(GateError):
        retrieval.validate("team/one", "main")
    with pytest.raises(GateError):
        retrieval.chunks({"../escape.py": "bad"})


def test_failed_paid_embedding_is_not_retried(database, monkeypatch):
    import httpx

    monkeypatch.setenv("SDLC_PAID_EMBEDDINGS", "1")
    monkeypatch.setenv("LIVE_MODEL_API_KEY", "unit-test-placeholder")
    calls = []

    def fail(*args, **kwargs):
        calls.append(1)
        raise httpx.ConnectError("unavailable")

    monkeypatch.setattr(httpx.Client, "post", fail)
    assert embeddings.cached_vectors(["task"]) is None
    assert embeddings.cached_vectors(["task"]) is None
    assert len(calls) == 1


def test_successful_embedding_is_cached(database, monkeypatch):
    import httpx

    monkeypatch.setenv("SDLC_PAID_EMBEDDINGS", "1")
    monkeypatch.setenv("LIVE_MODEL_API_KEY", "unit-test-placeholder")
    calls = []

    def response(*args, **kwargs):
        calls.append(kwargs["json"])
        return httpx.Response(
            200,
            json={"data": [{"index": 0, "embedding": [1.0] * 128}]},
            request=httpx.Request("POST", "https://api.openai.com/v1/embeddings"),
        )

    monkeypatch.setattr(httpx.Client, "post", response)
    assert embeddings.cached_vectors(["task"]) == [[1.0] * 128]
    assert embeddings.cached_vectors(["task"]) == [[1.0] * 128]
    assert len(calls) == 1 and calls[0]["dimensions"] == 128


def test_corrupt_chunk_is_rejected_against_exact_source(database):
    retrieval.index("team/one", SHA, FILES)
    with connection() as conn:
        conn.execute("UPDATE context_chunks SET content='invented code' WHERE repository_id='team/one'")
    with pytest.raises(GateError, match="Retrieved file"):
        retrieval.search("team/one", SHA, FILES, "create")


def test_sealed_candidate_context_has_fresh_identity(database):
    baseline = {
        "retrieval_enabled": True,
        "profile": {"repository": "team/one"},
        "base": {"sha": SHA},
        "files": FILES,
        "requirement": "create tasks",
        "criteria": ["Return title"],
    }
    retrieval.context_source(baseline)
    candidate = {
        **baseline,
        "base": {"sha": "c" * 40},
        "files": {**FILES, "src/app.py": 'def create():\n    return "new"\n'},
        "retrieval_required_paths": ["src/app.py"],
    }
    source, evidence = retrieval.context_source(candidate)
    assert evidence["commit_sha"] == "c" * 40
    assert evidence["uncommitted_paths"] == []
    assert source["src/app.py"] == candidate["files"]["src/app.py"]
    old = retrieval.search("team/one", SHA, FILES, "create", symbol="Tasks.create")
    assert old[0]["commit_sha"] == SHA


def test_non_openai_legacy_key_never_sent_to_openai(monkeypatch):
    monkeypatch.setenv("SDLC_PAID_EMBEDDINGS", "1")
    monkeypatch.setenv("LIVE_MODEL_PROVIDER", "anthropic")
    monkeypatch.setenv("LIVE_MODEL_API_KEY", "unit-test-placeholder")
    monkeypatch.delenv("LIVE_OPENAI_API_KEY", raising=False)
    monkeypatch.setattr(
        embeddings, "connection", lambda: pytest.fail("No request may be claimed with another provider key")
    )
    assert embeddings.cached_vectors(["task"]) is None


def test_retrieval_packs_ranked_hits_within_budget(monkeypatch):
    files = {
        "src/changed.py": "def changed():\n    return 1\n",
        "src/fit.py": "def helper():\n    return 2\n",
        "src/huge.py": "def huge():\n    return '" + ("x" * (retrieval.MAX_CONTEXT_CHARS + 50)) + "'\n",
    }
    changed = {**files, "src/changed.py": "def changed():\n    return 99\n"}
    monkeypatch.setattr(retrieval, "index", lambda *a, **kw: None)
    monkeypatch.setattr(
        retrieval,
        "search",
        lambda *a, **kw: [{"path": "src/huge.py"}, {"path": "src/fit.py"}],
    )
    source, provenance = retrieval.context_source(
        {
            "retrieval_enabled": True,
            "profile": {"repository": "team/one"},
            "base": {"sha": SHA},
            "files": files,
            "requirement": "update changed",
            "criteria": ["Return 99"],
        },
        changed,
    )
    assert "src/changed.py" in source
    assert "src/fit.py" in source
    assert "src/huge.py" not in source
    assert provenance["uncommitted_paths"] == ["src/changed.py"]
