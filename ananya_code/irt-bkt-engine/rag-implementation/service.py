"""
service.py — FastAPI service for the RAG engine.
"""

from fastapi import FastAPI, HTTPException
from pydantic import BaseModel
from typing import List, Optional

from rag.vector_store import retrieve

app = FastAPI(title="Synapse RAG Engine API")

class RetrieveRequest(BaseModel):
    concept_id: str
    query: Optional[str] = None
    top_k: int = 3

class TutorRequest(BaseModel):
    concept_id: str
    concept_name: str
    student_answer: str
    correct_answer: str
    misconception_tag: Optional[str] = None
    mastery_probability: float
    theta: float
    turn_number: int = 1

@app.get("/health")
def health_check():
    return {"status": "ok", "service": "rag-engine"}

@app.post("/ingest")
def ingest_all():
    """Rebuild the index from the NCERT PDFs + course learning material."""
    try:
        from rag.ingestion import rebuild_index
        return {"status": "success", **rebuild_index(verbose=False)}
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))

@app.post("/retrieve")
def retrieve_chunks(req: RetrieveRequest):
    """Retrieve top-k chunks for a concept."""
    try:
        chunks = retrieve(concept_id=req.concept_id, query=req.query, top_k=req.top_k)
        return {"chunks": [c.chunk.__dict__ for c in chunks]}
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))

@app.post("/tutor")
def get_tutoring(req: TutorRequest):
    """Personalised feedback for one answer (see rag.pipeline.tutor)."""
    try:
        from rag.pipeline import tutor
        resp = tutor(
            mode="feedback",
            concept_id=req.concept_id,
            topic_name=req.concept_name,
            student_answer=req.student_answer,
            correct_answer=req.correct_answer,
            misconception_tag=req.misconception_tag,
            mastery_probability=req.mastery_probability,
            theta=req.theta,
            turn_number=req.turn_number,
        )
        return {
            "response_text": resp.response_text,
            "retrieved_chunk_ids": resp.retrieved_chunk_ids,
            "turn_number": resp.turn_number,
            "sources": resp.sources,
            "check_item": resp.check_item,
        }
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))
