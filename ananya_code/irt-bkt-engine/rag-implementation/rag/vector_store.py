"""
vector_store.py — ChromaDB wrapper for storing and retrieving textbook chunks.
"""

import os
import re
from typing import Dict, List, Optional, Sequence

import chromadb

from .config import (
    CHROMA_COLLECTION_NAME,
    CHROMA_PERSIST_DIR,
    MAX_RELEVANT_DISTANCE,
    ALL_CHAPTERS,
)
from .models import EmbeddedChunk, RetrievedChunk, TextbookChunk

_client = None


def _get_client():
    global _client
    if _client is None:
        os.makedirs(CHROMA_PERSIST_DIR, exist_ok=True)
        _client = chromadb.PersistentClient(path=CHROMA_PERSIST_DIR)
    return _client


def _get_collection():
    return _get_client().get_or_create_collection(
        name=CHROMA_COLLECTION_NAME,
        metadata={"hnsw:space": "cosine"},
    )


def collection_count() -> int:
    return _get_collection().count()


def ingest(embedded_chunks: List[EmbeddedChunk]):
    """Write embedded chunks into ChromaDB."""
    if not embedded_chunks:
        return
    collection = _get_collection()
    collection.upsert(
        ids=[ec.chunk.chunk_id for ec in embedded_chunks],
        embeddings=[ec.embedding for ec in embedded_chunks],
        documents=[ec.chunk.text for ec in embedded_chunks],
        metadatas=[{
            "concept_id": ec.chunk.concept_id,
            "concept_name": ec.chunk.concept_name,
            "chapter": ec.chunk.chapter,
            "chunk_index": ec.chunk.chunk_index,
            "source": ec.chunk.source,
            "section": ec.chunk.section or "",
            "page": ec.chunk.page if ec.chunk.page is not None else -1,
            "kind": ec.chunk.kind or "text",
            "topic": ec.chunk.topic or "",
        } for ec in embedded_chunks],
    )


def _to_chunk(doc: str, meta: Dict) -> TextbookChunk:
    page = meta.get("page", -1)
    return TextbookChunk(
        concept_id=meta["concept_id"],
        concept_name=meta["concept_name"],
        chapter=meta["chapter"],
        chunk_index=meta["chunk_index"],
        text=doc,
        source=meta["source"],
        section=meta.get("section", ""),
        page=page if isinstance(page, int) and page >= 0 else None,
        kind=meta.get("kind", "text"),
        topic=meta.get("topic", ""),
    )


# ── Topic → chapter resolution ────────────────────────────────────────────────
# Portal topics arrive as UUIDs plus free-text names that vary between seed
# scripts ("Ohm's Law", "Ohm's Law & Resistance", "Physics - Electricity" …).
# Resolution order: exact course chapter → exact course topic → keywords.
# Order of keyword rules matters: magnetism names contain "electric", eye
# topics contain "light"/"refraction".
_CHAPTER_KEYWORDS = [
    (["Fluid Intelligence (Gf)"], r"fluid intelligence|\bgf\b|number series|analog|syllogism|matrix|deduct|reasoning|pattern|classification"),
    (["Magnetic Effects of Electric Current"], r"magnet|solenoid|fleming|thumb rule|induction|electromagnet|motor|generator|oersted|field line"),
    (["Sources of Energy"], r"sources of energy|fuel|solar|wind|biomass|biogas|hydro|nuclear|tidal|geothermal|ocean|sea\b"),
    (["Human Eye and the Colourful World"], r"\beye\b|vision|accommodation|myopia|hypermetropia|presbyopia|prism|colourful"),
    (["Light & Optics", "Human Eye and the Colourful World"], r"light|mirror|lens|refract|reflect|dispersion|optic|spectrum|scattering|tyndall"),
    (["Electricity"], r"electric|ohm|resist|current|circuit|voltage|potential difference|joule|heating|series|parallel|ammeter|voltmeter|charge|fuse"),
]


def _course_topics() -> Dict[str, str]:
    try:
        from .question_bank import topics
        return {t.lower(): c for t, c in topics().items()}
    except Exception:
        return {}


def resolve_chapters(*names: Optional[str]) -> List[str]:
    """Map topic/chapter names to store chapter groups (most specific name first)."""
    chapters_low = {c.lower(): c for c in ALL_CHAPTERS}
    course_topics = _course_topics()
    for name in names:
        if not name:
            continue
        low = name.lower().strip()
        if low in chapters_low:
            return [chapters_low[low]]
        if low in course_topics:
            return [course_topics[low]]
        for chapters, pattern in _CHAPTER_KEYWORDS:
            if re.search(pattern, low):
                return list(chapters)
    return []


def resolve_course_topic(topic_name: Optional[str]) -> Optional[str]:
    """Match a portal topic name to a course topic ("&" ≈ "and", small wording differences)."""
    if not topic_name:
        return None
    import difflib
    from .question_bank import topics

    def norm(t: str) -> str:
        t = t.lower().replace("&", " and ")
        return re.sub(r"[^a-z0-9]+", " ", t).strip()

    by_norm = {norm(t): t for t in topics()}
    key = norm(topic_name)
    if key in by_norm:
        return by_norm[key]
    match = difflib.get_close_matches(key, list(by_norm), n=1, cutoff=0.82)
    return by_norm[match[0]] if match else None


def _where(chapters: Sequence[str], exclude_exercises: bool,
           topic: Optional[str] = None, kinds: Optional[Sequence[str]] = None) -> Optional[Dict]:
    clauses = []
    if topic:
        clauses.append({"topic": topic})
    elif chapters:
        if len(chapters) == 1:
            clauses.append({"chapter": chapters[0]})
        else:
            clauses.append({"$or": [{"chapter": c} for c in chapters]})
    if kinds:
        clauses.append({"kind": kinds[0]} if len(kinds) == 1 else {"$or": [{"kind": k} for k in kinds]})
    elif exclude_exercises:
        clauses.append({"kind": {"$ne": "exercise"}})
    if not clauses:
        return None
    return clauses[0] if len(clauses) == 1 else {"$and": clauses}


def search(
    query: str,
    chapters: Optional[Sequence[str]] = None,
    top_k: int = 3,
    exclude_exercises: bool = True,
    max_distance: Optional[float] = MAX_RELEVANT_DISTANCE,
    exclude_ids: Optional[Sequence[str]] = None,
    topic: Optional[str] = None,
    kinds: Optional[Sequence[str]] = None,
) -> List[RetrievedChunk]:
    """
    Semantic search restricted to a course topic, or to the given chapter groups
    (all chapters if none), optionally to certain chunk kinds. Drops chunks beyond `max_distance` and near-duplicates (overlapping
    neighbours from the same section).
    """
    from .embedder import embed_query

    collection = _get_collection()
    if collection.count() == 0:
        return []
    chapters = list(chapters) if chapters else list(ALL_CHAPTERS)
    n = min(top_k * 3, collection.count())
    result = collection.query(
        query_embeddings=[embed_query(query)],
        n_results=n,
        where=_where(chapters, exclude_exercises, topic, kinds),
        include=["documents", "metadatas", "distances"],
    )
    out: List[RetrievedChunk] = []
    seen = set(exclude_ids or [])
    taken_positions = set()
    if not result["ids"] or not result["ids"][0]:
        return out
    for rid, doc, meta, dist in zip(
        result["ids"][0], result["documents"][0], result["metadatas"][0], result["distances"][0]
    ):
        if rid in seen:
            continue
        if max_distance is not None and dist > max_distance:
            continue
        pos = (meta["concept_id"], meta["chunk_index"])
        # skip the immediate neighbour of an already-picked chunk (they overlap)
        if (pos[0], pos[1] - 1) in taken_positions or (pos[0], pos[1] + 1) in taken_positions:
            continue
        taken_positions.add(pos)
        seen.add(rid)
        out.append(RetrievedChunk(chunk=_to_chunk(doc, meta), distance=dist))
        if len(out) >= top_k:
            break
    return out


def retrieve(concept_id: str, query: Optional[str] = None, top_k: int = 3) -> List[RetrievedChunk]:
    """
    Backwards-compatible retrieval used by the BKT demo orchestrator.

    `concept_id` may be a seed concept ID ("E13"), a store chapter group
    ("Electricity"), or a free-text topic/chapter name. Unknown IDs (e.g. portal
    UUIDs) fall back to a search over all physics chapters.
    """
    collection = _get_collection()

    if not query:
        result = collection.get(where={"concept_id": concept_id}, include=["documents", "metadatas"])
        if result["ids"]:
            rows = sorted(zip(result["documents"], result["metadatas"]), key=lambda x: x[1]["chunk_index"])
            return [RetrievedChunk(chunk=_to_chunk(d, m), distance=0.0) for d, m in rows[:top_k]]
        query = concept_id

    exact = collection.get(where={"concept_id": concept_id}, limit=1)
    if exact["ids"]:
        from .embedder import embed_query
        res = collection.query(
            query_embeddings=[embed_query(query)],
            n_results=top_k,
            where={"concept_id": concept_id},
            include=["documents", "metadatas", "distances"],
        )
        hits = [
            RetrievedChunk(chunk=_to_chunk(d, m), distance=dist)
            for d, m, dist in zip(res["documents"][0], res["metadatas"][0], res["distances"][0])
        ]
        # Seed concepts are tiny; top up with textbook passages from the same chapter.
        if len(hits) < top_k and hits:
            hits += search(query, [hits[0].chunk.chapter], top_k - len(hits),
                           exclude_ids=[h.chunk.chunk_id for h in hits])
        return hits

    return search(query, resolve_chapters(concept_id), top_k)


def clear_collection():
    """Clear all data from the collection (for re-ingestion)."""
    client = _get_client()
    try:
        client.delete_collection(CHROMA_COLLECTION_NAME)
    except Exception:
        pass
    _get_collection()
