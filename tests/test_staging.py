"""Unit tests for binary-safe tarball staging, monorepo workspace_root, and GitHub archive retrieval."""

from __future__ import annotations

import base64
import io
import json
import tarfile
from pathlib import Path
from types import SimpleNamespace

import pytest
from pydantic import ValidationError
from sdlc_platform.live import providers, sandbox, staging
from sdlc_platform.live.policy import GateError
from sdlc_platform.repositories import doctor as repo_doctor
from sdlc_platform.repositories import models as repo_models
from sdlc_platform.repositories.context import scope


def _make_tarball(entries: list[tuple[str, bytes | None, int | None]]) -> bytes:
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w:gz") as archive:
        for name, data, kind in entries:
            info = tarfile.TarInfo(name=name)
            if kind == tarfile.SYMTYPE:
                info.type = tarfile.SYMTYPE
                info.linkname = "/etc/passwd"
                archive.addfile(info)
            elif kind == tarfile.DIRTYPE:
                info.type = tarfile.DIRTYPE
                archive.addfile(info)
            else:
                payload = data or b""
                info.size = len(payload)
                archive.addfile(info, io.BytesIO(payload))
    return buf.getvalue()


def test_workspace_root_normalization_and_path_scoping() -> None:
    assert staging.normalize_workspace_root("") == ""
    assert staging.normalize_workspace_root("  frontend ") == "frontend"
    assert staging.normalize_workspace_root("services/billing") == "services/billing"

    for bad in ("/abs", "trail/", "a\\b", "../up", "a/../b", ".git/hooks", "bad space", "x" * 121):
        with pytest.raises(ValueError):
            staging.normalize_workspace_root(bad)

    assert staging.is_excluded("frontend/node_modules/pkg/index.js") is True
    assert staging.is_excluded("backend/src/main.py") is False
    assert staging.scoped_path("backend/src/main.py", "") == "backend/src/main.py"
    assert staging.scoped_path("backend/src/main.py", "backend") == "src/main.py"
    assert staging.scoped_path("frontend/src/main.ts", "backend") is None
    assert staging.scoped_path("backend/", "backend") is None
    assert staging.unscoped_path("src/**", "") == "src/**"
    assert staging.unscoped_path("src/**", "backend") == "backend/src/**"

    repo = repo_models.RepositoryInput(
        slug="org/monorepo",
        display_name="Monorepo Backend",
        workspace_root="backend",
    )
    assert repo.workspace_root == "backend"
    assert repo.allowed_paths == [
        "backend/src/**",
        "backend/tests/test_*.py",
        "backend/README.md",
        "backend/docs/**",
    ]

    with pytest.raises(ValidationError):
        repo_models.RepositoryInput(
            slug="org/monorepo",
            display_name="Bad",
            workspace_root="../outside",
        )


def test_extract_tarball_safe_binary_monorepo_and_guards(tmp_path: Path) -> None:
    png_bytes = b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDRbinary"
    tar_bytes = _make_tarball(
        [
            ("org-repo-abc123", None, tarfile.DIRTYPE),
            ("org-repo-abc123/frontend", None, tarfile.DIRTYPE),
            ("org-repo-abc123/frontend/node_modules/pkg/index.js", b"ignored", None),
            ("org-repo-abc123/frontend/src/logo.png", png_bytes, None),
            ("org-repo-abc123/frontend/src/app.ts", b"export const x = 1;\n", None),
            ("org-repo-abc123/backend/app.py", b"print('backend')\n", None),
        ]
    )
    dest = tmp_path / "extracted"
    summary = staging.extract_tarball_safe(tar_bytes, dest, workspace_root="frontend")
    assert summary["file_count"] == 2
    assert summary["binary_files"] == ["src/logo.png"]
    assert (dest / "src/logo.png").read_bytes() == png_bytes
    assert (dest / "src/app.ts").read_text() == "export const x = 1;\n"
    assert not (dest / "node_modules/pkg/index.js").exists()
    assert not (tmp_path / "extracted/backend").exists()

    with pytest.raises(GateError, match="symbolic link"):
        staging.extract_tarball_safe(
            _make_tarball([("root/link", None, tarfile.SYMTYPE)]),
            tmp_path / "sym",
        )

    with pytest.raises(GateError, match="staging limits"):
        staging.extract_tarball_safe(
            _make_tarball([("root/a.txt", b"hello", None), ("root/b.txt", b"world", None)]),
            tmp_path / "maxf",
            max_files=1,
        )

    with pytest.raises(GateError, match="Invalid repository tarball"):
        staging.extract_tarball_safe(b"not-a-gzip-tar", tmp_path / "badtar")

    # Root-level file inside tarball without parent dir triggers _strip_tar_root single-part branch cleanly
    root_tar = _make_tarball([("single_top_entry", b"x", None), ("root/ok.txt", b"ok", None)])
    res = staging.extract_tarball_safe(root_tar, tmp_path / "single")
    assert res["file_count"] == 1
    assert (tmp_path / "single/ok.txt").read_text() == "ok"


def test_extract_tarball_detects_escape_when_target_escapes(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    dot_tar = _make_tarball([(".", b"skip", None), ("root/ok.txt", b"hello", None)])
    assert staging.extract_tarball_safe(dot_tar, tmp_path / "dot")["file_count"] == 1

    with monkeypatch.context() as patched:
        patched.setattr(staging, "safe_path", lambda p: True)
        outside = _make_tarball([("root/../../escape.txt", b"bad", None)])
        with pytest.raises(GateError, match="escapes staging"):
            staging.extract_tarball_safe(outside, tmp_path / "escape")

    # Normal text overlay + regression staging with tarball and fallback text mode
    base_tar = _make_tarball(
        [
            ("root/backend/src/mod.py", b"def v():\n    return 1\n", None),
            ("root/backend/tests/test_mod.py", b"def test_v():\n    assert True\n", None),
            ("root/backend/assets/icon.bin", b"\x00\x01\x02\x03", None),
        ]
    )
    baseline = {
        "backend/src/mod.py": "def v():\n    return 1\n",
        "backend/tests/test_mod.py": "def test_v():\n    assert True\n",
    }
    candidate = {
        "backend/src/mod.py": "def v():\n    return 2\n",
        "backend/tests/test_mod.py": "def test_v():\n    assert False\n",
        "backend/tests/test_added.py": "def test_added():\n    assert True\n",
        "unrelated/file.py": "x = 1\n",
    }

    cand_dir = tmp_path / "cand_tar"
    staging.stage_workspace(
        cand_dir,
        files=candidate,
        baseline=baseline,
        base_tarball=base_tar,
        workspace_root="backend",
        regression=False,
    )
    assert "return 2" in (cand_dir / "src/mod.py").read_text()
    assert (cand_dir / "tests/test_added.py").exists()
    assert (cand_dir / "assets/icon.bin").read_bytes() == b"\x00\x01\x02\x03"

    reg_dir = tmp_path / "reg_tar"
    staging.stage_workspace(
        reg_dir,
        files=candidate,
        baseline=baseline,
        base_tarball=base_tar,
        workspace_root="backend",
        regression=True,
    )
    assert "return 2" in (reg_dir / "src/mod.py").read_text()
    assert "assert True" in (reg_dir / "tests/test_mod.py").read_text()
    assert not (reg_dir / "tests/test_added.py").exists()

    # Fallback text-tree staging (no tarball)
    txt_dir = tmp_path / "txt_fallback"
    staging.stage_workspace(
        txt_dir, files=candidate, baseline=baseline, workspace_root="backend", regression=False
    )
    assert (txt_dir / "src/mod.py").exists()
    assert not (txt_dir / "unrelated/file.py").exists()

    reg_txt = tmp_path / "txt_reg"
    staging.stage_workspace(
        reg_txt, files=candidate, baseline=baseline, workspace_root="backend", regression=True
    )
    assert "assert True" in (reg_txt / "tests/test_mod.py").read_text()

    with pytest.raises(GateError, match="Unsafe sandbox input"):
        staging.apply_overlay(tmp_path / "bad_ov", {"../escape.py": "bad"})
    with pytest.raises(GateError, match="Unsafe sandbox input"):
        staging._write_text_tree(tmp_path / "bad_txt", {"../escape.py": "bad"})


def test_providers_archive_scoped_tree_and_sandbox_tarball(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("LIVE_GITHUB_TOKEN", "ghp-test-token")
    archive_bytes = _make_tarball(
        [
            ("o-r-sha/backend/pyproject.toml", b"[project]\nname='x'\n", None),
            ("o-r-sha/backend/src/mod.py", b"def x():\n    return 1\n", None),
            ("o-r-sha/backend/tests/test_mod.py", b"def test_x():\n    assert True\n", None),
        ]
    )

    class FakeClient:
        def __init__(self, *a, **kw):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def get(self, url: str):
            is_codeload = "codeload" in url
            return SimpleNamespace(
                is_redirect=not is_codeload,
                is_error=False,
                status_code=200 if is_codeload else 302,
                headers={"location": "https://codeload.github.com/o/r/tar.gz/abc"},
                content=archive_bytes if is_codeload else b"",
            )

        def close(self):
            pass

        def request(self, method: str, path: str, json=None):
            if "git/trees/" in path:
                return SimpleNamespace(
                    status_code=200,
                    is_error=False,
                    is_redirect=False,
                    headers={},
                    json=lambda: {
                        "truncated": False,
                        "tree": [
                            {
                                "path": "backend/node_modules/skip.js",
                                "type": "blob",
                                "mode": "100644",
                                "sha": "s1",
                                "size": 5,
                            },
                            {
                                "path": "frontend/src/app.ts",
                                "type": "blob",
                                "mode": "100644",
                                "sha": "s2",
                                "size": 5,
                            },
                            {
                                "path": "backend/src/mod.py",
                                "type": "blob",
                                "mode": "100644",
                                "sha": "b1",
                                "size": 10,
                            },
                        ],
                    },
                )
            return SimpleNamespace(
                status_code=200,
                is_error=False,
                is_redirect=False,
                headers={},
                json=lambda: {"content": base64.b64encode(b"def x():\n    return 1\n").decode()},
            )

    monkeypatch.setattr(providers.httpx, "Client", FakeClient)
    with (
        scope({"repository": "o/r", "workspace_root": "backend", "baseline_tests": 1}),
        providers.GitHub() as gh,
    ):
        fetched = gh.files("t" * 40)
        assert list(fetched.keys()) == ["backend/src/mod.py"]
        downloaded = gh.archive("deadbeef")
        assert downloaded == archive_bytes

    # Sandbox verify accepts base_tarball cleanly
    monkeypatch.setattr(sandbox, "image_id", lambda: "sha256:" + "a" * 64)
    monkeypatch.setattr("sdlc_platform.operations.require_disk", lambda: None)
    monkeypatch.setattr(sandbox, "docker", lambda *a, **kw: SimpleNamespace(stdout="img\n", returncode=0))
    monkeypatch.setattr(
        sandbox,
        "execute",
        lambda name: (
            0,
            json.dumps(
                [
                    {"kind": "lint", "status": "passed"},
                    {
                        "kind": "unit_tests",
                        "status": "passed",
                        "tests": 1,
                        "failures": 0,
                        "errors": 0,
                        "skipped": 0,
                    },
                    {
                        "kind": "regression_tests",
                        "status": "passed",
                        "tests": 1,
                        "failures": 0,
                        "errors": 0,
                        "skipped": 0,
                    },
                ]
            ).encode(),
        ),
    )
    with scope({"repository": "o/r", "workspace_root": "backend", "baseline_tests": 1}):
        ev = sandbox.verify(
            {"backend/src/mod.py": "def x():\n    return 2\n"},
            {"backend/src/mod.py": "def x():\n    return 1\n"},
            "cand-1",
            base_tarball=archive_bytes,
        )
        assert all(item["status"] == "passed" for item in ev)

        # Monorepo normalize=True re-attaches workspace_root to formatted files & issue paths
        monkeypatch.setattr(
            sandbox,
            "execute",
            lambda name, *, formatter_input: (
                1,
                json.dumps(
                    {
                        "files": {"src/mod.py": "def x():\n    return 2\n"},
                        "issues": [{"code": "E501", "path": "src/mod.py", "line": 1, "column": 1}],
                    }
                ).encode(),
            ),
        )
        with pytest.raises(sandbox.CodeCheckError) as cc_exc:
            sandbox.verify(
                {"backend/src/mod.py": "def x():\n    return 2\n"},
                {"backend/src/mod.py": "def x():\n    return 1\n"},
                "cand-1",
                normalize=True,
                base_tarball=archive_bytes,
            )
        assert cc_exc.value.issues[0]["path"] == "backend/src/mod.py"

    # Tarball bounded read prevents oversized extraction regardless of header size
    import tempfile

    with tempfile.TemporaryDirectory() as td:
        oversized_tar = _make_tarball([("o-r-sha/backend/src/big.py", b"x" * 100, None)])
        with pytest.raises(GateError, match="safe staging limits"):
            staging.extract_tarball_safe(
                oversized_tar, Path(td) / "out", workspace_root="backend", max_bytes=20
            )

    # Confirm repo doctor accepts monorepo workspace_root during validation
    assert repo_doctor


def test_github_files_selects_enterprise_stack_manifests(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("LIVE_GITHUB_TOKEN", "ghp-test-token")

    class ManifestClient:
        def __init__(self, *a, **kw):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def close(self):
            pass

        def request(self, method: str, path: str, json=None):
            if "git/trees/" in path:
                return SimpleNamespace(
                    status_code=200,
                    is_error=False,
                    is_redirect=False,
                    headers={},
                    json=lambda: {
                        "truncated": False,
                        "tree": [
                            {
                                "path": "services/api/App.csproj",
                                "type": "blob",
                                "mode": "100644",
                                "sha": "s1",
                                "size": 10,
                            },
                            {
                                "path": "services/api/NuGet.Config",
                                "type": "blob",
                                "mode": "100644",
                                "sha": "s2",
                                "size": 10,
                            },
                        ],
                    },
                )
            return SimpleNamespace(
                status_code=200,
                is_error=False,
                is_redirect=False,
                headers={},
                json=lambda: {"content": base64.b64encode(b"<Project />").decode()},
            )

    monkeypatch.setattr(providers.httpx, "Client", ManifestClient)
    with (
        scope({"repository": "o/r", "stack_adapter": "dotnet-xunit", "workspace_root": "services/api"}),
        providers.GitHub() as gh,
    ):
        files = gh.files("t" * 40)
        assert set(files) == {"services/api/App.csproj", "services/api/NuGet.Config"}
