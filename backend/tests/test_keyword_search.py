"""Keyword search over the knowledge base (live test 2026-12-22, ADR-055).
On the owner's PC an Arabic document was never found (every score 0.00),
"Who owns the Vega telescope?" ranked a long unrelated paper above the table
holding the answer, and "What does hello.md say?" found nothing because the
file's name was not searchable."""

import hashlib
import math
import re

import pytest
from qdrant_client.models import PointStruct

from app.models import Document, DocumentStatus
from app.services.knowledge.embedder import KEYWORD_INDEX_VERSION, get_embedder, keywords
from app.services.knowledge.ingestion import ingest_document, reindex_outdated_collections
from app.services.knowledge.router import retrieve
from app.services.knowledge.store import ensure_collection, get_qdrant, qdrant_name
from tests.test_chunking_hashing import make_collection

ARABIC_NOTES = (
    "ملاحظات المكتبة\nمكتبة الواحة تفتح أبوابها الساعة التاسعة صباحا، ومديرتها سلمى القحطاني.\n"
)
TELESCOPES = b"Name\tFocal length mm\tOwner\nPolaris\t1200\tMarta Klein\nVega\t750\tYusuf Demir\n"
# the shape of the paper that won every question on the owner's PC: long
# paragraphs made mostly of common words
PAPER = "\n\n".join(
    f"The input {i} and the current generation context are used to retrieve the experts whose "
    f"associated texts best match the query under the router, and the position that triggers it is "
    f"constructed from the prefix up to that position, so the retrieved experts are conditioned "
    f"on what the context already has in the cache. Who does the routing is the question, "
    f"and how it does so is what the {i} ablation is for."
    for i in range(12)
).encode()


async def _seed(db, files: dict[str, bytes], name: str = "samples"):
    collection = await make_collection(db, name)
    for filename, data in files.items():
        document = await ingest_document(db, collection, filename, None, data)
        assert document.status == DocumentStatus.EMBEDDED, document.error
    return collection


async def _sources(db, query: str, **kwargs) -> list[str]:
    return [c.source for c in (await retrieve(db, query, **kwargs)).chunks]


# --- what the live test asked ---------------------------------------------------------


async def test_an_arabic_document_is_found_by_an_arabic_question(db_session, qdrant):
    await _seed(db_session, {"notes.txt": ARABIC_NOTES.encode("utf-16"), "paper.txt": PAPER})
    result = await retrieve(db_session, "من مديرة مكتبة الواحة؟")
    assert result.chunks[0].source == "notes.txt"
    assert result.chunks[0].score > 0.1


async def test_common_words_do_not_outrank_the_words_that_matter(db_session, qdrant):
    await _seed(db_session, {"paper.txt": PAPER, "telescopes.tsv": TELESCOPES})
    assert (await _sources(db_session, "Who owns the Vega telescope?"))[0] == "telescopes.tsv"


async def test_a_file_named_in_the_question_is_found(db_session, qdrant):
    hello = b"Lycosa agent live test for Sprint 17 Phase D."
    await _seed(
        db_session, {"paper.txt": PAPER, "hello.md": hello, "kiln.md": b"The kiln fires at 980."}
    )
    assert (await _sources(db_session, "What does hello.md say?"))[0] == "hello.md"


async def test_a_named_file_opens_with_its_beginning(db_session, qdrant):
    chapters = "\n\n".join(f"Chapter {i}. " + f"word{i} " * 100 for i in range(6)).encode()
    await _seed(db_session, {"guide.v2.txt": chapters, "paper.txt": PAPER})
    result = await retrieve(db_session, "What is guide.v2.txt about?", top_k=3)
    assert [c.source for c in result.chunks] == ["guide.v2.txt"] * 3
    assert result.chunks[0].text.startswith("Chapter 0.")
    # and with a passage that fits, that one first
    result = await retrieve(db_session, "What does guide.v2.txt say in chapter 4 on word4?")
    assert "word4" in result.chunks[0].text


async def test_a_question_nothing_matches_gets_openings_not_collisions(db_session, qdrant):
    """A paraphrase may share no word with its answer, so passages are still
    offered, with an honest score: hash collisions used to rank them."""
    await _seed(db_session, {"paper.txt": PAPER, "telescopes.tsv": TELESCOPES})
    result = await retrieve(db_session, "Volcano insurance premiums")
    assert {c.score for c in result.chunks} == {0.0}
    assert {c.source for c in result.chunks[:2]} == {"paper.txt", "telescopes.tsv"}
    assert (await retrieve(db_session, "Volcano insurance", min_score=0.01)).chunks == []


async def test_scores_rank_across_collections(db_session, qdrant):
    await _seed(db_session, {"paper.txt": PAPER}, name="papers")
    await _seed(db_session, {"telescopes.tsv": TELESCOPES}, name="tables")
    result = await retrieve(db_session, "Vega telescope owner")
    assert result.chunks[0].collection == "tables"
    assert [c.score for c in result.chunks] == sorted(c.score for c in result.chunks)[::-1]


# --- words ----------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("written", "asked"),
    [
        ("المكتبة", "مكتبة"),  # the article
        ("والمكتبة", "المكتبة"),
        ("مَكْتَبَة", "مكتبة"),  # vowel marks
        ("مكتبـــة", "مكتبه"),  # tatweel, ta marbuta
        ("أحمد", "احمد"),  # alef forms
        ("ﻣﻜﺘﺒﺔ", "مكتبة"),  # presentation forms, as PDFs store them
        ("٢٠٢٦", "2026"),
        ("Café", "cafe"),
        ("Straße", "STRASSE"),
        ("telescopes", "telescope"),
        ("Ёлка", "елка"),
    ],
)
def test_forms_of_a_word_match(written, asked):
    assert keywords(written) == keywords(asked) != []


def test_common_words_are_dropped_unless_nothing_else_is_left():
    assert keywords("Who owns the Vega telescope?") == ["own", "vega", "telescope"]
    assert keywords("من هي مديرة المكتبة؟") == keywords("مديرة المكتبة")
    assert keywords("who are you") == ["who", "are", "you"]


def test_identifiers_split_at_underscores_and_dots():
    assert keywords("uplink_port 14243v1.pdf") == ["uplink", "port", "14243v1", "pdf"]


def test_scripts_without_spaces_match_by_character_pairs():
    assert set(keywords("望远镜")) & set(keywords("这台望远镜属于谁"))
    assert keywords("हिन्दी") == ["हिन्दी"]  # vowel signs stay in the word


# --- collections indexed before this version ------------------------------------------


def _old_vector(text: str, dim: int) -> list[float]:
    """The first hashing embedder, frozen: ASCII words only."""
    vector = [0.0] * dim
    for token in re.findall(r"[a-z0-9]+", text.lower()):
        digest = hashlib.md5(token.encode()).digest()
        vector[int.from_bytes(digest[:4], "big") % dim] += 1.0 if digest[4] % 2 == 0 else -1.0
    norm = math.sqrt(sum(v * v for v in vector)) or 1.0
    return [v / norm for v in vector]


async def _old_collection(db, name: str, texts: dict[str, str]):
    collection = await make_collection(db, name)
    await ensure_collection(qdrant_name(collection.id), collection.embedding_dim)
    points = []
    for index, (filename, text) in enumerate(texts.items()):
        document = Document(
            collection_id=collection.id,
            filename=filename,
            size_bytes=len(text),
            sha256="0" * 64,
            status=DocumentStatus.EMBEDDED,
            chunk_count=1,
        )
        db.add(document)
        await db.flush()
        points.append(
            PointStruct(
                id=index + 1,
                vector=_old_vector(text, collection.embedding_dim),
                payload={"document_id": str(document.id), "filename": filename, "text": text},
            )
        )
    await db.commit()
    await get_qdrant().upsert(collection_name=qdrant_name(collection.id), points=points)
    return collection


async def test_an_old_collection_is_reindexed_in_place(db_session, qdrant):
    others = {f"n{i}.txt": f"entry number {i} about ferries" for i in range(300)}
    collection = await _old_collection(db_session, "old", {**others, "notes.txt": ARABIC_NOTES})
    name = qdrant_name(collection.id)
    before = (await get_qdrant().retrieve(name, [301], with_vectors=True))[0]
    assert not any(before.vector)  # the old index saw no words in it

    assert await reindex_outdated_collections(db_session) == 301  # more than one batch
    assert (await _sources(db_session, "مديرة مكتبة الواحة"))[0] == "notes.txt"
    points, _ = await get_qdrant().scroll(name, limit=1000, with_vectors=True)
    assert len(points) == 301  # updated, not duplicated
    assert all(any(p.vector) for p in points)
    assert {p.payload["index_version"] for p in points} == {KEYWORD_INDEX_VERSION}
    after = (await get_qdrant().retrieve(name, [301]))[0]
    assert after.payload["text"] == ARABIC_NOTES  # the rest of the payload is kept
    assert after.payload["document_id"] == before.payload["document_id"]

    assert await reindex_outdated_collections(db_session) == 0  # nothing left to do


async def test_new_documents_need_no_reindex(db_session, qdrant):
    await _seed(db_session, {"telescopes.tsv": TELESCOPES})
    await make_collection(db_session, "empty")  # no vectors yet
    assert await reindex_outdated_collections(db_session) == 0


async def test_one_failing_collection_does_not_stop_the_others(db_session, qdrant, monkeypatch):
    bad = await _old_collection(db_session, "bad", {"a.txt": "alpha"})
    await _old_collection(db_session, "good", {"notes.txt": ARABIC_NOTES})
    real = get_qdrant().scroll

    async def scroll(collection_name, **kwargs):
        if collection_name == qdrant_name(bad.id):
            raise RuntimeError("qdrant hiccup")
        return await real(collection_name, **kwargs)

    monkeypatch.setattr(get_qdrant(), "scroll", scroll)
    with pytest.raises(RuntimeError, match="hiccup"):  # so the caller tries again later
        await reindex_outdated_collections(db_session)
    assert (await _sources(db_session, "مكتبة الواحة", collection_name="good")) == ["notes.txt"]


def test_the_embedder_still_returns_unit_vectors_of_the_configured_size():
    embedder = get_embedder("hashing")
    vector, empty = embedder.embed(["wolf spider", "؟!"])
    assert len(vector) == embedder.dim and math.isclose(sum(v * v for v in vector), 1.0)
    assert not any(empty)
