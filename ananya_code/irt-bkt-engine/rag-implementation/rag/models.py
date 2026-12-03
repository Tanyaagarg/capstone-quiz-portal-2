"""
models.py — Data types for the RAG engine.
"""

from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional


@dataclass
class TextbookChunk:
    """A raw chunk of textbook content before embedding."""
    concept_id: str
    concept_name: str
    chapter: str
    chunk_index: int
    text: str
    source: str
    section: str = ""          # e.g. "11.6 Factors on which resistance depends"
    page: Optional[int] = None  # printed textbook page number, when known
    kind: str = "text"         # text | summary | activity | example | exercise | material | notes | worked_example
    topic: str = ""            # course topic name (learning material); "" for textbook passages

    @property
    def chunk_id(self) -> str:
        return f"{self.concept_id}_{self.chunk_index}"

    def citation(self) -> str:
        parts = [self.source]
        if self.section:
            parts.append(f"§{self.section}")
        if self.page:
            parts.append(f"p. {self.page}")
        return ", ".join(parts)


@dataclass
class EmbeddedChunk:
    """A textbook chunk with its vector embedding."""
    chunk: TextbookChunk
    embedding: List[float]


@dataclass
class RetrievedChunk:
    """A chunk retrieved from the vector store, with its cosine distance (lower = closer)."""
    chunk: TextbookChunk
    distance: Optional[float] = None


@dataclass
class ConceptContent:
    """Raw content entry for a concept, used during ingestion."""
    concept_id: str
    concept_name: str
    chapter: str
    sections: List[str]  # Each section will become one TextbookChunk


@dataclass
class PrerequisiteStatus:
    """A prerequisite topic and the student's mastery of it (None = never assessed)."""
    name: str
    mastery: Optional[float] = None


@dataclass
class ChatMessage:
    role: str      # "user" | "assistant"
    content: str


@dataclass
class TutoringContext:
    """All context required to generate a tutor response."""
    concept_id: str
    concept_name: str
    student_answer: str
    correct_answer: str
    misconception_tag: Optional[str]
    mastery_probability: float
    theta: float
    retrieved_chunks: List[RetrievedChunk]
    turn_number: int = 1
    prerequisite_gaps: List[str] = field(default_factory=list)

    # ── Added for personalised, mode-aware tutoring ──────────────────────────
    mode: str = "feedback"                 # feedback | hint | chat
    is_correct: Optional[bool] = None
    question_text: str = ""
    options: Dict[str, str] = field(default_factory=dict)   # {"A": "...", ...}
    chapter_name: str = ""
    theta_se: Optional[float] = None
    prerequisites: List[PrerequisiteStatus] = field(default_factory=list)
    prerequisite_chunks: List[RetrievedChunk] = field(default_factory=list)
    user_query: str = ""
    hint_level: int = 1
    history: List[ChatMessage] = field(default_factory=list)
    solution: str = ""                       # teacher's worked explanation (question bank)
    item_difficulty: Optional[float] = None  # IRT b of this question, if calibrated
    check_item: Optional[Any] = None         # question_bank.BankQuestion follow-up
    approach: Optional[str] = None           # explanation route (tutor_store.APPROACHES)
    failed_approaches: List[str] = field(default_factory=list)  # routes that didn't help this student before
    cache_meta: Dict[str, Any] = field(default_factory=dict)    # question_id/topic/origin for cache rows


@dataclass
class TutoringResponse:
    """The output from the AI tutor."""
    response_text: str
    retrieved_chunk_ids: List[str]
    turn_number: int
    sources: List[Dict[str, str]] = field(default_factory=list)
    profile: Dict[str, str] = field(default_factory=dict)
    used_llm: bool = True
    check_item: Optional[Dict[str, Any]] = None   # {"question_id", "question_text", "options"} — no answer
    approach: Optional[str] = None
    cached: bool = False


@dataclass
class TutoringTurn:
    """Audit record for a single tutoring turn (to be saved to the database)."""
    session_id: str
    concept_id: str
    student_answer: Optional[str]
    misconception_tag: Optional[str]
    retrieved_chunk_ids: List[str]
    theta: Optional[float]
    mastery_at_turn: float
    tutor_response: str
    turn_number: int
