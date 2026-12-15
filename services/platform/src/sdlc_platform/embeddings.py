"""Explicitly enabled, cached OpenAI reranking; failures fall back without retries."""

import math
import os

import httpx

from .domain import digest
from .storage import connection

MODEL = "text-embedding-3-small"


def cached_vectors(texts):
    from .live.ledger import limits

    if os.environ.get("SDLC_PAID_EMBEDDINGS") != "1" or limits():
        return None
    key = os.environ.get("LIVE_OPENAI_API_KEY")
    if not key and os.environ.get("LIVE_MODEL_PROVIDER", "openai") == "openai":
        key = os.environ.get("LIVE_MODEL_API_KEY")
    if not key or not texts or len(texts) > 51 or sum(map(len, texts)) > 150000:
        return None
    identity = digest({"model": MODEL, "dimensions": 128, "texts": texts})
    # Claim commits before the external call. An ambiguous failure is never automatically charged again.
    with connection() as conn:
        claimed = conn.execute(
            "INSERT INTO embedding_requests(id,status) VALUES(%s,'pending') ON CONFLICT DO NOTHING RETURNING id",
            (identity,),
        ).fetchone()
        if not claimed:
            row = conn.execute(
                "SELECT vectors FROM embedding_requests WHERE id=%s AND status='complete'", (identity,)
            ).fetchone()
            return row[0] if row else None
    try:
        with httpx.Client(timeout=30, follow_redirects=False) as client:
            response = client.post(
                "https://api.openai.com/v1/embeddings",
                headers={"Authorization": "Bearer " + key},
                json={"model": MODEL, "dimensions": 128, "input": texts, "encoding_format": "float"},
            )
            response.raise_for_status()
            data = sorted(response.json()["data"], key=lambda item: item["index"])
            values = [item["embedding"] for item in data]
            if (
                len(values) != len(texts)
                or [item["index"] for item in data] != list(range(len(texts)))
                or any(
                    len(v) != 128 or any(not isinstance(n, (float, int)) or not math.isfinite(n) for n in v)
                    for v in values
                )
            ):
                raise ValueError("Invalid embedding response")
        from psycopg.types.json import Jsonb

        with connection() as conn:
            conn.execute(
                "UPDATE embedding_requests SET status='complete',vectors=%s WHERE id=%s",
                (Jsonb(values), identity),
            )
        return values
    except (httpx.HTTPError, ValueError, KeyError, TypeError):
        with connection() as conn:
            conn.execute("UPDATE embedding_requests SET status='failed' WHERE id=%s", (identity,))
        return None


def rerank(query, hits):
    values = cached_vectors([query[:12000], *[h["path"] + " " + h["content"][:12000] for h in hits]])
    if not values:
        return hits

    def score(pair):
        _, vector = pair
        return sum(a * b for a, b in zip(values[0], vector, strict=True)) / (
            (sum(a * a for a in values[0]) * sum(b * b for b in vector)) ** 0.5 or 1
        )

    return [hit for hit, _ in sorted(zip(hits, values[1:], strict=True), key=score, reverse=True)]
