import asyncio
import logging
import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Request, UploadFile, status
from sqlalchemy import delete, func, select, update

from app.api.deps import DbDep, Principal, require_roles
from app.db.session import get_runtime_sessionmaker
from app.models import Document, EmbeddingJob, KnowledgeCollection, RetrievalRequest
from app.models.user import ROLE_ADMIN, ROLE_OPERATOR
from app.schemas.knowledge import (
    CollectionCreate,
    CollectionOut,
    CollectionUpdate,
    DocumentOut,
    RetrieveRequest,
    RetrieveResponse,
)
from app.services.audit import audit
from app.services.knowledge.embedder import get_embedder
from app.services.knowledge.ingestion import CollectionDeletedError, ingest_document
from app.services.knowledge.router import UnknownCollectionError, retrieve
from app.services.knowledge.store import KnowledgeStoreError, drop_collection, qdrant_name

logger = logging.getLogger("lycosa.knowledge")

router = APIRouter(prefix="/knowledge", tags=["knowledge"])

OperatorDep = Annotated[Principal, Depends(require_roles(ROLE_ADMIN, ROLE_OPERATOR))]

MAX_UPLOAD_BYTES = 20 * 1024 * 1024  # 20 MB per document (v1)


async def _get_collection(db: DbDep, collection_id: uuid.UUID) -> KnowledgeCollection:
    collection = (
        await db.execute(select(KnowledgeCollection).where(KnowledgeCollection.id == collection_id))
    ).scalar_one_or_none()
    if collection is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Collection not found")
    return collection


def _out(collection: KnowledgeCollection, documents: int) -> CollectionOut:
    out = CollectionOut.model_validate(collection)
    out.document_count = documents
    return out


@router.post("/collections", response_model=CollectionOut, status_code=status.HTTP_201_CREATED)
async def create_collection(
    body: CollectionCreate, principal: OperatorDep, request: Request, db: DbDep
) -> CollectionOut:
    existing = (
        await db.execute(select(KnowledgeCollection).where(KnowledgeCollection.name == body.name))
    ).scalar_one_or_none()
    if existing is not None:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"Collection {body.name!r} already exists",
        )
    embedder = get_embedder()
    collection = KnowledgeCollection(
        name=body.name,
        description=body.description,
        embedding_backend=embedder.name,
        embedding_dim=embedder.dim,
        created_by_user_id=principal.id if principal.type == "user" else None,
    )
    db.add(collection)
    await db.flush()
    await audit(
        db,
        action="knowledge.collection.create",
        **principal.audit_actor(),
        resource_type="knowledge_collection",
        resource_id=str(collection.id),
        detail={"name": body.name},
        ip_address=request.client.host if request.client else None,
    )
    await db.commit()
    await db.refresh(collection)
    return CollectionOut.model_validate(collection)


@router.get("/collections", response_model=list[CollectionOut])
async def list_collections(db: DbDep, _principal: OperatorDep) -> list[CollectionOut]:
    collections = await db.scalars(select(KnowledgeCollection).order_by(KnowledgeCollection.name))
    counted = await db.execute(
        select(Document.collection_id, func.count()).group_by(Document.collection_id)
    )
    documents = {collection_id: count for collection_id, count in counted}
    return [_out(c, documents.get(c.id, 0)) for c in collections]


@router.patch("/collections/{collection_id}", response_model=CollectionOut)
async def update_collection(
    collection_id: uuid.UUID,
    body: CollectionUpdate,
    principal: OperatorDep,
    request: Request,
    db: DbDep,
) -> CollectionOut:
    collection = await _get_collection(db, collection_id)
    collection.description = (body.description or "").strip() or None
    await audit(
        db,
        action="knowledge.collection.update",
        **principal.audit_actor(),
        resource_type="knowledge_collection",
        resource_id=str(collection.id),
        detail={"name": collection.name},
        ip_address=request.client.host if request.client else None,
    )
    documents = await db.scalar(
        select(func.count()).select_from(Document).where(Document.collection_id == collection_id)
    )
    await db.commit()
    await db.refresh(collection)
    return _out(collection, documents or 0)


@router.delete("/collections/{collection_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_collection(
    collection_id: uuid.UUID, principal: OperatorDep, request: Request, db: DbDep
) -> None:
    """Delete a collection: its Qdrant vectors, then its documents and their
    embedding jobs (Ticket #105). Vectors go first so a Qdrant outage aborts
    the request before any metadata is lost; retrieval audit rows are kept
    with their collection reference nulled out."""
    collection = await _get_collection(db, collection_id)
    try:
        await drop_collection(qdrant_name(collection.id))
    except KnowledgeStoreError as exc:
        raise HTTPException(status_code=status.HTTP_502_BAD_GATEWAY, detail=str(exc)) from exc

    document_ids = select(Document.id).where(Document.collection_id == collection_id)
    await db.execute(delete(EmbeddingJob).where(EmbeddingJob.document_id.in_(document_ids)))
    await db.execute(delete(Document).where(Document.collection_id == collection_id))
    await db.execute(
        update(RetrievalRequest)
        .where(RetrievalRequest.collection_id == collection_id)
        .values(collection_id=None)
    )
    await db.delete(collection)
    await audit(
        db,
        action="knowledge.collection.delete",
        **principal.audit_actor(),
        resource_type="knowledge_collection",
        resource_id=str(collection_id),
        detail={"name": collection.name},
        ip_address=request.client.host if request.client else None,
    )
    await db.commit()


@router.post(
    "/collections/{collection_id}/documents",
    response_model=DocumentOut,
    status_code=status.HTTP_201_CREATED,
)
async def upload_document(
    collection_id: uuid.UUID, file: UploadFile, _principal: OperatorDep, db: DbDep
) -> DocumentOut:
    """Upload and synchronously ingest a document (text/markdown/code/PDF).

    Extraction or embedding problems are reported on the returned document's
    `status`/`error`, not as a 5xx.

    Ingestion runs shielded, on its own DB session: if the caller times out or
    disconnects mid-run, the pipeline still finishes and records its terminal
    state (Ticket #104) — the document lands on embedded/failed instead of
    hanging in 'uploaded' with its job 'running' forever."""
    collection = await _get_collection(db, collection_id)
    data = await file.read()
    if len(data) > MAX_UPLOAD_BYTES:
        raise HTTPException(
            status_code=status.HTTP_413_REQUEST_ENTITY_TOO_LARGE,
            detail=f"Document exceeds {MAX_UPLOAD_BYTES // (1024 * 1024)} MB limit",
        )
    await db.commit()  # the ingestion has its own connection to the database (F-24)
    filename = file.filename or "unnamed"
    content_type = file.content_type

    async def _run() -> Document:
        async with get_runtime_sessionmaker()() as session:
            return await ingest_document(session, collection, filename, content_type, data)

    dispatch = asyncio.create_task(_run())
    dispatch.add_done_callback(_log_orphaned_ingestion)
    try:
        document = await asyncio.shield(dispatch)
    except CollectionDeletedError as exc:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc
    return DocumentOut.model_validate(document)


def _log_orphaned_ingestion(dispatch: "asyncio.Task[Document]") -> None:
    """An ingestion that outlives its request has nobody awaiting it; surface
    unexpected crashes in the log instead of a silent 'never retrieved'."""
    if dispatch.cancelled():
        return
    exc = dispatch.exception()
    # a collection deleted mid-ingest is a handled outcome (409), not a crash
    if exc is not None and not isinstance(exc, CollectionDeletedError):
        logger.error("document ingestion failed after client disconnect", exc_info=exc)


@router.get("/collections/{collection_id}/documents", response_model=list[DocumentOut])
async def list_documents(
    collection_id: uuid.UUID, db: DbDep, _principal: OperatorDep
) -> list[DocumentOut]:
    await _get_collection(db, collection_id)
    documents = (
        (
            await db.execute(
                select(Document)
                .where(Document.collection_id == collection_id)
                .order_by(Document.created_at.desc())
            )
        )
        .scalars()
        .all()
    )
    return [DocumentOut.model_validate(d) for d in documents]


@router.post("/retrieve", response_model=RetrieveResponse)
async def retrieve_knowledge(
    body: RetrieveRequest, principal: OperatorDep, db: DbDep
) -> RetrieveResponse:
    """Semantic retrieval via the Knowledge Router. The caller never names a
    node; omit `collection` to search across all collections (federated)."""
    try:
        result = await retrieve(
            db,
            body.query,
            collection_name=body.collection,
            top_k=body.top_k,
            requested_by_user_id=principal.id if principal.type == "user" else None,
            requested_by_api_key_id=principal.id if principal.type == "api_key" else None,
        )
    except UnknownCollectionError as exc:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail=f"Collection {exc.args[0]!r} not found"
        ) from None
    return RetrieveResponse(**result.model_dump())
