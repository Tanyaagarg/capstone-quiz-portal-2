"""
embedder.py — sentence-transformers wrapper for generating text embeddings.
"""

import threading
from typing import List
from sentence_transformers import SentenceTransformer
from .models import TextbookChunk, EmbeddedChunk
from .config import EMBEDDING_MODEL

# Load model lazily, once. FastAPI runs sync endpoints in a thread pool, so
# concurrent requests (e.g. the quiz review fetching two answers at a time)
# would otherwise each load their own copy and run PyTorch in parallel, which
# oversubscribes the CPU and stalls both requests. One lock covers loading and
# encoding; a single query encodes in milliseconds, so serialising is cheap.
_model = None
_lock = threading.Lock()

def _get_model() -> SentenceTransformer:
    global _model
    if _model is None:
        with _lock:
            if _model is None:
                _model = SentenceTransformer(EMBEDDING_MODEL)
    return _model

def embed_chunks(chunks: List[TextbookChunk]) -> List[EmbeddedChunk]:
    """Generate embeddings for a list of textbook chunks."""
    if not chunks:
        return []
    
    model = _get_model()
    # Prefix chapter/section so short passages still carry their topic.
    texts = [
        f"{chunk.concept_name}. {chunk.section}. {chunk.text}" if chunk.section
        else f"{chunk.concept_name}. {chunk.text}"
        for chunk in chunks
    ]
    with _lock:
        embeddings = model.encode(texts, show_progress_bar=False)
    
    embedded_chunks = []
    for i, chunk in enumerate(chunks):
        # convert numpy array to list
        embedded_chunks.append(EmbeddedChunk(chunk=chunk, embedding=embeddings[i].tolist()))
        
    return embedded_chunks

def embed_query(query: str) -> List[float]:
    """Generate embedding for a single query string."""
    model = _get_model()
    with _lock:
        embedding = model.encode([query], show_progress_bar=False)[0]
    return embedding.tolist()
