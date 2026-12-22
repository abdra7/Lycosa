"""Knowledge Router (SDD FR-9): semantic retrieval without the caller ever
naming a node or physical location.

v1 is "federated-lite": when no collection is named, the query is embedded
once per backend and searched across every collection, merged by score with
freshness as tiebreak. Real multi-node federation implements this same
interface later.
"""

import asyncio
import time
import uuid

from pydantic import BaseModel
from qdrant_client.models import ScoredPoint
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.metrics import RETRIEVAL_DURATION, RETRIEVALS_TOTAL
from app.models import KnowledgeCollection, RetrievalRequest
from app.services.knowledge.embedder import (
    HashingEmbedder,
    KeywordQuery,
    get_embedder,
)
from app.services.knowledge.store import qdrant_name, search

# Upper bound on a retrieval query (ADR-030). The API rejects longer queries;
# internal callers (a task prompt reused as the query, rendered workflow
# queries) are clipped so embedding cost and the persisted row stay bounded.
MAX_QUERY_CHARS = 8192

# Keyword collections: how many hash-vector matches are re-scored by their
# actual words (ADR-055). Collisions rank some right answers well below the top.
KEYWORD_CANDIDATES = 200


class RetrievedChunk(BaseModel):
    text: str
    source: str  # filename
    collection: str
    score: float
    document_id: str


class RetrievalResult(BaseModel):
    chunks: list[RetrievedChunk]
    context_text: str
    latency_ms: float


class UnknownCollectionError(LookupError):
    pass


def _build_context(chunks: list[RetrievedChunk]) -> str:
    return "\n\n---\n\n".join(f"[{c.collection}/{c.source}] {c.text}" for c in chunks)


# relevance, the text's own share of it, reading order
Rank = tuple[float, float, int]


def _rank(
    points: list[ScoredPoint], collection: str, by_keyword: KeywordQuery | None
) -> list[tuple[Rank, RetrievedChunk]]:
    ranked = []
    for point in points:
        payload = point.payload or {}
        text, source = payload.get("text", ""), payload.get("filename", "unknown")
        score, own = by_keyword.score(source, text) if by_keyword else (point.score, 0.0)
        chunk = RetrievedChunk(
            text=text,
            source=source,
            collection=collection,
            score=score,
            document_id=payload.get("document_id", ""),
        )
        ranked.append(((score, own, -payload.get("chunk_index", 0)), chunk))
    return ranked


async def retrieve(
    db: AsyncSession,
    query: str,
    collection_name: str | None = None,
    top_k: int = 5,
    requested_by_user_id: uuid.UUID | None = None,
    requested_by_api_key_id: uuid.UUID | None = None,
    min_score: float = 0.0,
) -> RetrievalResult:
    started = time.perf_counter()
    query = query[:MAX_QUERY_CHARS]

    if collection_name is not None:
        found = (
            await db.execute(
                select(KnowledgeCollection).where(KnowledgeCollection.name == collection_name)
            )
        ).scalar_one_or_none()
        if found is None:
            raise UnknownCollectionError(collection_name)
        collections = [found]
    else:
        collections = list(
            (
                await db.execute(
                    select(KnowledgeCollection).order_by(KnowledgeCollection.updated_at.desc())
                )
            ).scalars()
        )

    # embed the query once per distinct backend (collections may differ)
    query_vectors: dict[str, list[float]] = {}
    by_keyword = KeywordQuery(query)
    ranked: list[tuple[Rank, RetrievedChunk]] = []
    for collection in collections:
        backend = collection.embedding_backend
        if backend not in query_vectors:
            # CPU-bound: keep it off the event loop that serves every client
            vectors = await asyncio.to_thread(get_embedder(backend).embed, [query])
            query_vectors[backend] = vectors[0]
        keyword = backend == HashingEmbedder.name
        limit = max(top_k, KEYWORD_CANDIDATES) if keyword else top_k
        points = await search(qdrant_name(collection.id), query_vectors[backend], limit)
        # scoring reads every candidate's words: CPU-bound as well
        ranked += await asyncio.to_thread(
            _rank, points, collection.name, by_keyword if keyword else None
        )

    # merge across collections by relevance; equal passages come in reading
    # order, so a question with no matching word ("what is this about?") gets
    # the openings. Collection order (freshness) breaks the remaining ties
    # because sort is stable.
    ranked.sort(key=lambda item: item[0], reverse=True)
    chunks = [chunk for _, chunk in ranked]
    if min_score > 0.0:
        chunks = [c for c in chunks if c.score >= min_score]
    chunks = chunks[:top_k]

    latency_ms = (time.perf_counter() - started) * 1000
    RETRIEVALS_TOTAL.inc()
    RETRIEVAL_DURATION.observe(latency_ms / 1000)
    db.add(
        RetrievalRequest(
            query=query,
            collection_id=collections[0].id if collection_name is not None else None,
            top_k=top_k,
            results_count=len(chunks),
            latency_ms=latency_ms,
            requested_by_user_id=requested_by_user_id,
            requested_by_api_key_id=requested_by_api_key_id,
        )
    )
    await db.commit()

    return RetrievalResult(
        chunks=chunks, context_text=_build_context(chunks), latency_ms=latency_ms
    )
