"""Qdrant vector store access. One Qdrant collection per KnowledgeCollection."""

import asyncio
import uuid
from collections.abc import Callable
from typing import Any

from qdrant_client import AsyncQdrantClient
from qdrant_client.http.exceptions import ResponseHandlingException
from qdrant_client.models import (
    Distance,
    FieldCondition,
    Filter,
    MatchValue,
    PointStruct,
    ScoredPoint,
    VectorParams,
)

from app.core.config import get_settings
from app.core.proxy import http_options

_client: AsyncQdrantClient | None = None


class KnowledgeStoreError(RuntimeError):
    """A Qdrant operation failed; message names the service and URL to check."""


class KnowledgeStoreUnavailableError(KnowledgeStoreError):
    """Qdrant didn't answer at all."""


def _store_error(operation: str, exc: Exception) -> KnowledgeStoreError:
    url = get_settings().qdrant_url
    away = isinstance(exc, ResponseHandlingException)  # what the client makes of no answer
    return (KnowledgeStoreUnavailableError if away else KnowledgeStoreError)(
        f"Qdrant {operation} failed (url {url}): {exc} — is the qdrant service running?"
    )


def get_qdrant() -> AsyncQdrantClient:
    global _client
    if _client is None:
        settings = get_settings()
        _client = AsyncQdrantClient(
            url=settings.qdrant_url,
            api_key=settings.qdrant_api_key or None,
            **http_options(settings.qdrant_url),
        )
    return _client


def set_qdrant(client: AsyncQdrantClient | None) -> None:
    """Test seam: swap in an in-memory client."""
    global _client
    _client = client


def qdrant_name(collection_id: uuid.UUID) -> str:
    return f"kc_{collection_id.hex}"


async def ensure_collection(name: str, dim: int) -> None:
    client = get_qdrant()
    try:
        if not await client.collection_exists(name):
            await client.create_collection(
                collection_name=name,
                vectors_config=VectorParams(size=dim, distance=Distance.COSINE),
            )
    except Exception as exc:
        raise _store_error(f"collection setup for {name!r}", exc) from exc


async def drop_collection(name: str) -> None:
    """Delete a Qdrant collection and its vectors; a collection that never
    ingested a document has no Qdrant collection, which is fine."""
    client = get_qdrant()
    try:
        if await client.collection_exists(name):
            await client.delete_collection(name)
    except Exception as exc:
        raise _store_error(f"delete of {name!r}", exc) from exc


async def upsert_chunks(
    name: str, vectors: list[list[float]], payloads: list[dict[str, Any]]
) -> None:
    points = [
        PointStruct(id=str(uuid.uuid4()), vector=vector, payload=payload)
        for vector, payload in zip(vectors, payloads, strict=True)
    ]
    try:
        await get_qdrant().upsert(collection_name=name, points=points)
    except Exception as exc:
        raise _store_error(f"upsert into {name!r}", exc) from exc


async def search(name: str, vector: list[float], top_k: int) -> list[ScoredPoint]:
    client = get_qdrant()
    try:
        # a collection with no ingested documents has no Qdrant collection yet
        if not await client.collection_exists(name):
            return []
        response = await client.query_points(
            collection_name=name, query=vector, limit=top_k, with_payload=True
        )
    except Exception as exc:
        raise _store_error(f"search in {name!r}", exc) from exc
    return list(response.points)


REINDEX_BATCH = 256


async def reindex_points(
    name: str, version: int, embed: Callable[[list[dict[str, Any]]], list[list[float]]]
) -> int:
    """Re-embed, in place, the points whose payload `index_version` isn't
    `version`; `embed` turns their payloads into vectors. Safe to interrupt:
    each batch is marked as it is written. Returns how many were updated."""
    client = get_qdrant()
    if not await client.collection_exists(name):
        return 0
    outdated = Filter(
        must_not=[FieldCondition(key="index_version", match=MatchValue(value=version))]
    )
    updated, offset = 0, None
    while True:
        records, offset = await client.scroll(
            name, scroll_filter=outdated, limit=REINDEX_BATCH, offset=offset, with_payload=True
        )
        if records:
            payloads = [record.payload or {} for record in records]
            vectors = await asyncio.to_thread(embed, payloads)
            await client.upsert(
                collection_name=name,
                points=[
                    PointStruct(
                        id=record.id, vector=vector, payload={**payload, "index_version": version}
                    )
                    for record, payload, vector in zip(records, payloads, vectors, strict=True)
                ],
            )
            updated += len(records)
        if offset is None:
            return updated
