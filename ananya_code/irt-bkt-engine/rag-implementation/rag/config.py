"""
config.py — Configuration for the RAG engine.
"""

import os
from dotenv import load_dotenv

_RAG_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

# Load .env file if present — use the .env in the rag-implementation directory
# regardless of the working directory the server is started from.
load_dotenv(os.path.join(_RAG_ROOT, ".env"))

# ── RAG tutoring triggers and constraints ─────────────────────────────────────
# The mastery threshold below which RAG tutoring is triggered.
# This is set to 0.85, lower than BKT's formal mastery threshold of 0.95,
# to catch concepts that are weak but not formally "unmastered" before they
# become a big problem.
RAG_MASTERY_THRESHOLD = 0.85

# Maximum number of tutoring turns allowed per weak-concept cycle.
MAX_TUTORING_TURNS = 5

# Legacy word cap (kept for imports); per-profile budgets live in WORD_BUDGETS.
MAX_TUTOR_RESPONSE_WORDS = 220

# ── Student-profile bands ─────────────────────────────────────────────────────
# Ability (IRT theta, ~N(0,1) in the calibration population).
THETA_LOW = -0.8    # below → "foundational"
THETA_HIGH = 0.8    # above → "advanced"
# If theta's standard error is above this, theta is too uncertain to trust and
# the profile leans on concept mastery instead.
THETA_SE_UNRELIABLE = 0.9

# Concept mastery (BKT / IRT mastery probability).
MASTERY_WEAK = 0.40      # below → "weak"
MASTERY_SECURE = RAG_MASTERY_THRESHOLD  # at/above → "secure"

# A prerequisite counts as a gap below this mastery.
PREREQ_GAP_THRESHOLD = 0.60
MAX_PREREQS_IN_PROMPT = 2

# Approximate word budgets per ability band (feedback/chat). Hints are shorter.
WORD_BUDGETS = {"foundational": 230, "intermediate": 200, "advanced": 170}
HINT_WORD_BUDGET = 90
CORRECT_SECURE_WORD_BUDGET = 90

# ── Vector Store and Embeddings ───────────────────────────────────────────────
# all-MiniLM-L6-v2 is small, fast, and sufficient for short textbook passages.
EMBEDDING_MODEL = "all-MiniLM-L6-v2"

# Number of chunks to retrieve for the main concept.
TOP_K_CHUNKS = 3
# Chunks whose cosine distance is above this are treated as "not relevant".
MAX_RELEVANT_DISTANCE = 0.62

# ChromaDB collection name (kept for backwards compatibility with existing DBs).
CHROMA_COLLECTION_NAME = "ncert_class9_science"

_default_db_path = os.path.join(_RAG_ROOT, "chroma_db")
CHROMA_PERSIST_DIR = os.environ.get("CHROMA_PERSIST_DIR", _default_db_path)

# ── NCERT source PDFs ─────────────────────────────────────────────────────────
NCERT_PDF_DIR = os.environ.get(
    "NCERT_PDF_DIR", os.path.join(_RAG_ROOT, "data", "ncert_pdfs")
)

# file stem -> (store chapter group, NCERT chapter number, NCERT chapter title)
# Chapter groups use the same names as the course dataset (dataset/results/*.csv),
# which is what the quiz portal's chapters are seeded from.
NCERT_CATALOGUE = {
    "jesc109": ("Light & Optics", 9, "Light – Reflection and Refraction"),
    "jesc110": ("Human Eye and the Colourful World", 10, "The Human Eye and the Colourful World"),
    "jesc111": ("Electricity", 11, "Electricity"),
    "jesc112": ("Magnetic Effects of Electric Current", 12, "Magnetic Effects of Electric Current"),
}

# All chapter groups the tutor can draw on (default search scope).
ALL_CHAPTERS = [
    "Electricity",
    "Magnetic Effects of Electric Current",
    "Light & Optics",
    "Human Eye and the Colourful World",
    "Sources of Energy",
    "Fluid Intelligence (Gf)",
]
PHYSICS_CHAPTERS = ALL_CHAPTERS  # backwards-compatible alias

# ── Course dataset (question bank + learning material) ────────────────────────
# Default: <workspace>/dataset/results, four levels above rag-implementation.
_DATASET_DIR = os.environ.get(
    "COURSE_DATASET_DIR",
    os.path.abspath(os.path.join(_RAG_ROOT, "..", "..", "..", "..", "dataset", "results")),
)
QUESTION_BANK_CSV = os.environ.get("QUESTION_BANK_CSV", os.path.join(_DATASET_DIR, "calibrated_questions.csv"))
LEARNING_MATERIAL_CSV = os.environ.get("LEARNING_MATERIAL_CSV", os.path.join(_DATASET_DIR, "learning_material.csv"))

# Retrieval mix per request: curated topic material + NCERT textbook passages.
TOP_K_MATERIAL = 2
TOP_K_TEXTBOOK = 2

# Follow-up "check yourself" item targeting, relative to the student's theta.
# Weaker students get an item slightly easier than their level (confidence +
# consolidation); stronger students get a stretch item.
CHECK_ITEM_OFFSET = {"foundational": -0.5, "intermediate": 0.0, "advanced": 0.6}
# |b - theta| beyond this flags a question as "hard for them" / "easy for them".
DIFFICULTY_GAP = 1.0

# ── LLM Configuration (Ollama) ────────────────────────────────────────────────
OLLAMA_HOST = os.environ.get("OLLAMA_HOST", "http://localhost:11434")
OLLAMA_MODEL = os.environ.get("OLLAMA_MODEL", "llama3.1:8b")
OLLAMA_TEMPERATURE = float(os.environ.get("OLLAMA_TEMPERATURE", "0.3"))
OLLAMA_NUM_CTX = int(os.environ.get("OLLAMA_NUM_CTX", "6144"))
# Just under the Node backend's 180 s request timeout.
OLLAMA_TIMEOUT_S = int(os.environ.get("OLLAMA_TIMEOUT_S", "170"))
# How many past chat messages to include in chat mode.
CHAT_HISTORY_MESSAGES = 6

# ── Persistent tutor state (shared response cache + approach history) ────────
TUTOR_STATE_DB = os.environ.get("TUTOR_STATE_DB", os.path.join(_RAG_ROOT, "data", "tutor_state.db"))
# Bump when prompts change in a way that should invalidate cached responses.
PROMPT_VERSION = "2026-12-03.2"
