"""Commit-scoped, deterministic context retrieval. No network or model calls."""

import ast
import hashlib
import math
import re
from pathlib import PurePosixPath

from .domain import digest
from .live.policy import GateError, safe_path
from .storage import connection

DIMENSIONS = 128


def vector(text):
    values = [0.0] * DIMENSIONS
    for token in re.findall(r"[a-z_][a-z_0-9]*", text.lower()):
        hashed = hashlib.sha256(token.encode()).digest()
        values[int.from_bytes(hashed[:4], "big") % DIMENSIONS] += 1 if hashed[4] & 1 else -1
    norm = math.sqrt(sum(v * v for v in values)) or 1
    return [v / norm for v in values]


def literal(values):
    return "[" + ",".join(str(v) for v in values) + "]"


def migrate(conn):
    conn.execute("CREATE EXTENSION IF NOT EXISTS vector")
    conn.execute("""CREATE TABLE IF NOT EXISTS context_indexes (
        repository_id text NOT NULL, commit_sha text NOT NULL, content_digest text NOT NULL,
        created_at timestamptz NOT NULL DEFAULT now(), PRIMARY KEY(repository_id,commit_sha))""")
    conn.execute("""CREATE TABLE IF NOT EXISTS context_chunks (
        repository_id text NOT NULL, commit_sha text NOT NULL, path text NOT NULL,
        symbol text NOT NULL, line integer NOT NULL, content text NOT NULL,
        file_digest text NOT NULL, embedding vector(128) NOT NULL,
        PRIMARY KEY(repository_id,commit_sha,path,symbol,line),
        FOREIGN KEY(repository_id,commit_sha) REFERENCES context_indexes ON DELETE CASCADE)""")
    conn.execute(
        "CREATE TABLE IF NOT EXISTS embedding_requests (id text PRIMARY KEY,status text NOT NULL,vectors jsonb,created_at timestamptz NOT NULL DEFAULT now())"
    )
    conn.execute("INSERT INTO schema_versions VALUES (10) ON CONFLICT DO NOTHING")


def chunks(files):
    result = []
    for path, content in sorted(files.items()):
        if not safe_path(path):
            raise GateError("Unsafe context path")
        suffix = PurePosixPath(path).suffix
        if suffix not in {
            ".py",
            ".md",
            ".rst",
            ".txt",
            ".ts",
            ".tsx",
            ".js",
            ".mjs",
            ".cjs",
            ".mts",
            ".cts",
        } and not PurePosixPath(path).name.startswith("README"):
            continue
        fingerprint = digest(content)
        lines = content.splitlines()
        for start in range(0, len(lines), 60):
            result.append((path, "", start + 1, "\n".join(lines[start : start + 60])[:12000], fingerprint))
        if suffix in {".ts", ".tsx", ".js", ".mjs", ".cjs", ".mts", ".cts"}:
            # Lexical export summaries are navigation hints, not a semantic TypeScript AST.
            pattern = r"^\s*(?:export\s+(?:default\s+)?)?(?:async\s+)?(?:function|class|interface|type|const|let|enum)\s+([A-Za-z_$][\w$]*)"
            for line, text in enumerate(lines, 1):
                match = re.match(pattern, text)
                if match:
                    result.append(
                        (path, match[1], line, "\n".join(lines[line - 1 : line + 19])[:12000], fingerprint)
                    )
        if suffix == ".py":
            try:
                tree = ast.parse(content)
            except SyntaxError:
                continue

            def symbols(node, prefix="", lines=lines, path=path, fingerprint=fingerprint):
                for child in ast.iter_child_nodes(node):
                    if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                        name = prefix + child.name
                        summary = "\n".join(
                            lines[child.lineno - 1 : min(child.end_lineno, child.lineno + 20)]
                        )
                        result.append((path, name, child.lineno, summary, fingerprint))
                        symbols(child, name + ".")

            symbols(tree)
    return result


def validate(repository, sha):
    if not re.fullmatch(r"[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+", repository) or not re.fullmatch(
        r"[a-f0-9]{40}", sha
    ):
        raise GateError("Context requires a repository identity and immutable commit SHA")


def index(repository, sha, files):
    validate(repository, sha)
    fingerprint = digest(files)
    records = chunks(files)
    with connection() as conn:
        conn.execute("SELECT pg_advisory_xact_lock(hashtextextended(%s,0))", (repository + sha,))
        old = conn.execute(
            "SELECT content_digest FROM context_indexes WHERE repository_id=%s AND commit_sha=%s",
            (repository, sha),
        ).fetchone()
        if old:
            if old[0] != fingerprint:
                raise GateError("Commit context changed; refusing stale or misidentified source")
            return
        conn.execute(
            "INSERT INTO context_indexes(repository_id,commit_sha,content_digest) VALUES(%s,%s,%s)",
            (repository, sha, fingerprint),
        )
        for path, symbol, line, content, file_digest in records:
            conn.execute(
                "INSERT INTO context_chunks VALUES(%s,%s,%s,%s,%s,%s,%s,%s::vector)",
                (
                    repository,
                    sha,
                    path,
                    symbol,
                    line,
                    content,
                    file_digest,
                    literal(vector(path + " " + symbol + " " + content)),
                ),
            )


def search(repository, sha, files, query, *, path=None, symbol=None, limit=12):
    validate(repository, sha)
    if not 1 <= limit <= 50:
        raise GateError("Context result limit must be 1–50")
    with connection() as conn:
        identity = conn.execute(
            "SELECT content_digest FROM context_indexes WHERE repository_id=%s AND commit_sha=%s",
            (repository, sha),
        ).fetchone()
        if not identity or identity[0] != digest(files):
            raise GateError("Context does not match the checked-out commit snapshot")
        rows = conn.execute(
            """SELECT path,symbol,line,content,file_digest FROM context_chunks
            WHERE repository_id=%s AND commit_sha=%s AND (%s::text IS NULL OR path=%s)
            AND (%s::text IS NULL OR symbol=%s)
            ORDER BY embedding <=> %s::vector,path,line,symbol LIMIT %s""",
            (repository, sha, path, path, symbol, symbol, literal(vector(query)), limit),
        ).fetchall()
    output = []
    for file, name, line, content, fingerprint in rows:
        if (
            file not in files
            or digest(files[file]) != fingerprint
            or line < 1
            or not "\n".join(files[file].splitlines()[line - 1 :]).startswith(content)
        ):
            raise GateError("Retrieved file differs from target commit")
        output.append(
            {
                "path": file,
                "symbol": name,
                "line": line,
                "content": content,
                "file_digest": fingerprint,
                "commit_sha": sha,
                "repository_id": repository,
            }
        )
    if path is None and symbol is None:
        from .embeddings import rerank

        return rerank(query, output)
    return output


def context_source(context, files=None):
    """Retrieve baseline context; always include every changed file, explicitly uncommitted."""
    baseline = context["files"]
    current = files if files is not None else baseline
    repository = context.get("profile", {}).get("repository")
    sha = context["base"]["sha"]
    # Legacy workflow histories and deterministic fixtures retain their original payload.
    if not context.get("retrieval_enabled"):
        return {p: c for p, c in current.items() if p != "uv.lock"}, None
    index(repository, sha, baseline)
    hits = search(repository, sha, baseline, context["requirement"] + " " + " ".join(context["criteria"]))
    required = {p for p in current if current[p] != baseline.get(p)}
    selected = (
        required
        | set(context.get("retrieval_required_paths", []))
        | {h["path"] for h in hits}
        | {p for p in current if p in {"pyproject.toml", "Dockerfile", "compose.yaml"}}
    )
    source = {p: current[p] for p in sorted(selected) if p in current and p != "uv.lock"}
    if sum(len(c) for c in source.values()) > 100000:
        raise GateError("Required context exceeds review budget; split the ticket into smaller changes")
    return source, {
        "repository_id": repository,
        "commit_sha": sha,
        "matches": hits,
        "catalog": sorted(current),
        "workspace_digest": digest(current),
        "uncommitted_paths": sorted(required),
        "engine": "local-hash-vector-v1",
    }
