"""What the Knowledge page shows of a collection, and its description."""

import uuid

from httpx import AsyncClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.security import API_KEY_HEADER
from app.models import AuditLog
from tests.conftest import OPERATOR_EMAIL, bearer, login
from tests.test_knowledge_ingest import create_collection, upload

COLLECTIONS = "/api/v1/knowledge/collections"


async def test_each_collection_says_how_many_documents_it_has(
    client: AsyncClient, users: dict, qdrant
) -> None:
    token = await login(client, OPERATOR_EMAIL)
    full = await create_collection(client, token, name="full")
    assert full["document_count"] == 0
    await create_collection(client, token, name="none")
    for name, data in (("a.md", b"# One"), ("b.txt", b"Two"), ("empty.txt", b"")):
        await upload(client, token, full["id"], name, data)
    listed = (await client.get(COLLECTIONS, headers=bearer(token))).json()
    # one that couldn't be read is in the list of documents too, with its reason
    assert {c["name"]: c["document_count"] for c in listed} == {"full": 3, "none": 0}


async def test_a_description_can_be_changed_and_taken_away(
    client: AsyncClient, users: dict, qdrant, db_session: AsyncSession
) -> None:
    token = await login(client, OPERATOR_EMAIL)
    made = await create_collection(client, token, name="docs")
    await upload(client, token, made["id"], "a.md", b"# One")
    url = f"{COLLECTIONS}/{made['id']}"
    changed = await client.patch(url, json={"description": " Manuals "}, headers=bearer(token))
    assert changed.status_code == 200, changed.text
    assert (changed.json()["description"], changed.json()["document_count"]) == ("Manuals", 1)
    # bots and agents know a collection by its name: it stays, whatever is sent
    await client.patch(url, json={"description": "", "name": "other"}, headers=bearer(token))
    listed = (await client.get(COLLECTIONS, headers=bearer(token))).json()
    assert [(c["name"], c["description"]) for c in listed] == [("docs", None)]
    actions = list(await db_session.scalars(select(AuditLog.action)))
    assert actions.count("knowledge.collection.update") == 2


async def test_who_may_change_a_description(
    client: AsyncClient, users: dict, qdrant, node_api_key: tuple
) -> None:
    token = await login(client, OPERATOR_EMAIL)
    url = f"{COLLECTIONS}/{(await create_collection(client, token))['id']}"
    body = {"description": "x"}
    assert (await client.patch(url, json=body)).status_code == 401
    node = {API_KEY_HEADER: node_api_key[0]}
    assert (await client.patch(url, json=body, headers=node)).status_code == 403
    missing = f"{COLLECTIONS}/{uuid.uuid4()}"
    assert (await client.patch(missing, json=body, headers=bearer(token))).status_code == 404
    assert (await client.patch(url, json={}, headers=bearer(token))).status_code == 422
