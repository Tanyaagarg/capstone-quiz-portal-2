"""
ingestion.py — Build the vector index from NCERT chapter PDFs + seed concept notes.

Sources: the four physics NCERT chapter PDFs and the course learning
material CSV (one row per topic, all six chapters).

This is the single, reproducible way to (re)build the index. `scripts/seed.py`,
`cli.py --ingest` and `POST /ingest` all call `rebuild_index()`.

Pipeline per PDF page:
  1. extract text (pypdf), read the printed page number from the page header
  2. clean NCERT layout artefacts (bold-heading repeats, glyph names, reprint lines)
  3. split into sections at numbered headings (e.g. "11.6 FACTORS ON WHICH ...")
  4. tag each block's kind: text / summary / activity / example / exercise
  5. sentence-aware chunking (~900 chars, 1-sentence overlap)
"""

import os
import re
from dataclasses import dataclass
from typing import Iterable, List, Optional, Tuple

from .config import LEARNING_MATERIAL_CSV, NCERT_CATALOGUE, NCERT_PDF_DIR
from .models import TextbookChunk

TARGET_CHARS = 900
MAX_CHARS = 1300
MIN_CHARS = 120

# ── Cleaning ──────────────────────────────────────────────────────────────────

# NCERT renders bold headings 5 times on top of each other; pypdf concatenates
# them: "Activity 11.2Activity 11.2Activity 11.2" → "Activity 11.2"
_REPEAT_RE = re.compile(r"(.{2,80}?)\1{3,}")      # 4+ copies of a fragment
_CHAR_REPEAT_RE = re.compile(r"(.)\1{4,}")           # 5+ copies of one character
_PAGE_HEADER_RE = re.compile(r"^\s*(?:Science\s*(\d{2,3})|[A-Z][A-Za-z ,–\-’']{2,60}?\s(\d{2,3}))\s*$")
_REPRINT_RE = re.compile(r"Reprint\s+20\d\d-\d\d")
_GLYPH_RE = re.compile(r"/square\d*|/H17\w*|/\w+\d+(?=\s)")
_HEADING_RE = re.compile(r"^(\d{1,2}\.\d{1,2}(?:\.\d{1,2})?)\s+(.{3,90})$")


def _collapse_repeats(line: str) -> str:
    prev = None
    while prev != line:
        prev = line
        line = _CHAR_REPEAT_RE.sub(r"\1", _REPEAT_RE.sub(r"\1", line))
    return line


def _clean_line(line: str) -> str:
    line = _REPRINT_RE.sub("", line)
    line = _GLYPH_RE.sub("•", line)
    line = _collapse_repeats(line)
    return re.sub(r"[ \t]+", " ", line).strip()


def _page_number(lines: List[str]) -> Tuple[Optional[int], List[str]]:
    """Find and strip the printed page header ("Science174" / "Electricity 193")."""
    page = None
    kept = []
    for i, ln in enumerate(lines):
        m = _PAGE_HEADER_RE.match(ln) if (i < 2 or i >= len(lines) - 2) else None
        if m and page is None:
            page = int(m.group(1) or m.group(2))
            continue
        kept.append(ln)
    return page, kept


# ── Section / kind detection ──────────────────────────────────────────────────

@dataclass
class _Block:
    section: str
    kind: str
    page: Optional[int]
    lines: List[str]


def _kind_for_marker(line: str) -> Optional[str]:
    u = line.upper().strip()
    if u.startswith("EXERCISES") or u == "QUESTIONS" or u.startswith("QUESTIONS"):
        return "exercise"
    if u.startswith("WHAT YOU HAVE LEARNT"):
        return "summary"
    if re.match(r"^ACTIVITY\s+\d", u):
        return "activity"
    if re.match(r"^EXAMPLE\s+\d", u):
        return "example"
    return None


def _sentence_case(title: str) -> str:
    return title[:1].upper() + title[1:].lower() if title.isupper() else title


def _blocks_from_pages(pages: Iterable[Tuple[Optional[int], List[str]]], ch_no: int) -> List[_Block]:
    blocks: List[_Block] = []
    section = "Introduction"
    kind = "text"
    current = _Block(section, kind, None, [])
    in_exercises = False  # end-of-chapter exercises run to the end of the PDF

    for page, lines in pages:
        for ln in lines:
            if not ln or ln == "?":
                continue
            heading = _HEADING_RE.match(ln)
            is_heading = (
                bool(heading)
                and heading.group(1).split(".")[0] == str(ch_no)   # "11.4 …" in chapter 11
                and heading.group(2)[:1].isupper()
                and (ln.isupper() or len(ln) < 70)
                and not in_exercises
            )
            marker = _kind_for_marker(ln)

            if is_heading or marker:
                if current.lines:
                    blocks.append(current)
                if is_heading:
                    num, title = heading.group(1), heading.group(2)
                    section = f"{num} {_sentence_case(title)}"
                    kind = "text"
                if marker:
                    kind = marker
                    if ln.upper().startswith("EXERCISES"):
                        in_exercises = True
                current = _Block(section, "exercise" if in_exercises else kind, page, [])
                if marker in ("activity", "example"):
                    current.lines.append(ln)
                continue

            # Activities/examples end at the next figure caption or heading; after
            # that, prose resumes. A caption line itself is still useful text.
            if current.kind in ("activity", "example") and re.match(r"^Figure\s+\d", ln):
                current.lines.append(ln)
                blocks.append(current)
                current = _Block(section, "text", page, [])
                continue

            if current.page is None:
                current.page = page
            current.lines.append(ln)

    if current.lines:
        blocks.append(current)
    return blocks


# ── Chunking ──────────────────────────────────────────────────────────────────

_SENT_SPLIT = re.compile(r"(?<=[.!?])\s+(?=[A-Z(•“\"])")


def _join_lines(lines: List[str]) -> str:
    text = ""
    for ln in lines:
        if not text:
            text = ln
        elif text.endswith("-") and not text.endswith(" -"):
            text = text[:-1] + ln          # hyphenated line wrap
        elif ln.startswith("•"):
            text += "\n" + ln
        else:
            text += " " + ln
    return text.strip()


def _chunk_text(text: str) -> List[str]:
    sentences = [s.strip() for s in _SENT_SPLIT.split(text) if s.strip()]
    chunks, cur = [], []
    cur_len = 0
    for s in sentences:
        if cur and cur_len + len(s) > TARGET_CHARS:
            chunks.append(" ".join(cur))
            cur = [cur[-1]] if len(cur[-1]) < 300 else []   # 1-sentence overlap
            cur_len = sum(len(x) for x in cur)
        cur.append(s)
        cur_len += len(s) + 1
    if cur:
        chunks.append(" ".join(cur))
    # hard-split pathological long chunks (tables)
    out = []
    for c in chunks:
        while len(c) > MAX_CHARS:
            cut = c.rfind(" ", 0, MAX_CHARS)
            out.append(c[:cut])
            c = c[cut:].strip()
        out.append(c)
    return out


def chunk_pdf(path: str) -> List[TextbookChunk]:
    from pypdf import PdfReader

    stem = os.path.splitext(os.path.basename(path))[0].lower()
    if stem not in NCERT_CATALOGUE:
        raise ValueError(f"{stem} is not in NCERT_CATALOGUE; add it in rag/config.py")
    chapter_group, ch_no, ch_title = NCERT_CATALOGUE[stem]

    reader = PdfReader(path)
    pages = []
    for pg in reader.pages:
        raw = (pg.extract_text() or "").splitlines()
        page_no, lines = _page_number([_clean_line(l) for l in raw])
        pages.append((page_no, [l for l in lines if l]))

    concept_id = f"NCERT_{stem.upper()}"
    source = f"NCERT Class 10 Science, Ch {ch_no}: {ch_title}"
    chunks: List[TextbookChunk] = []
    pending = ""   # carry very small blocks into the next one of the same section
    for block in _blocks_from_pages(pages, ch_no):
        text = _join_lines(block.lines)
        if pending:
            text = pending + " " + text
            pending = ""
        if len(text) < MIN_CHARS:
            pending = text
            continue
        for piece in _chunk_text(text):
            if len(piece) < 40:
                continue
            chunks.append(TextbookChunk(
                concept_id=concept_id,
                concept_name=ch_title,
                chapter=chapter_group,
                chunk_index=len(chunks),
                text=piece,
                source=source,
                section=block.section,
                page=block.page,
                kind=block.kind,
            ))
    return chunks


def find_pdfs(pdf_dir: str = NCERT_PDF_DIR) -> List[str]:
    if not os.path.isdir(pdf_dir):
        return []
    return sorted(
        os.path.join(pdf_dir, f) for f in os.listdir(pdf_dir)
        if f.lower().endswith(".pdf") and os.path.splitext(f)[0].lower() in NCERT_CATALOGUE
    )


# ── Course learning material (dataset/results/learning_material.csv) ─────────

def _slug(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "_", text.lower()).strip("_")[:60]


def _group_paragraphs(text: str, limit: int = TARGET_CHARS) -> List[str]:
    paras = [p.strip() for p in re.split(r"\n\s*\n", text) if p.strip()]
    out, cur = [], ""
    for p in paras:
        if cur and len(cur) + len(p) > limit:
            out.append(cur)
            cur = p
        else:
            cur = f"{cur}\n\n{p}" if cur else p
    if cur:
        out.append(cur)
    # paragraphs longer than MAX_CHARS get sentence-chunked
    return [piece for chunk in out for piece in (_chunk_text(chunk) if len(chunk) > MAX_CHARS else [chunk])]


def material_chunks(path: str = LEARNING_MATERIAL_CSV) -> List[TextbookChunk]:
    """
    One topic row → several chunks:
      learn_text  → "material" chunks (paragraph-grouped explanation)
      notes+formula → one "notes" chunk (key facts / formula sheet)
      examples    → one "worked_example" chunk per example
    """
    import csv

    if not os.path.exists(path):
        print(f"WARNING: learning material not found at {path}")
        return []
    out: List[TextbookChunk] = []
    with open(path, newline="", encoding="utf-8") as f:
        for row in csv.DictReader(f):
            chapter, topic = row["chapter"].strip(), row["topic"].strip()
            cid = f"LM_{_slug(topic)}"
            source = f"Synapse learning material — {topic}"
            pieces = []
            for part in _group_paragraphs(row.get("learn_text", "")):
                pieces.append(("material", part))
            notes = " ".join((row.get("notes") or "").split())
            formula = (row.get("formula") or "").strip()
            if notes or (formula and formula.upper() != "N/A"):
                txt = "Key points: " + notes.replace(" | ", "; ") if notes else ""
                if formula and len(formula) > 3:
                    txt += ("\n" if txt else "") + "Formulas: " + formula.replace(" | ", "; ")
                pieces.append(("notes", txt))
            examples = (row.get("examples") or "").strip()
            for ex in re.split(r"\n\s*(?=Example\s+\d+\s*:)", examples):
                if len(ex.strip()) > 40:
                    pieces.append(("worked_example", ex.strip()))
            for i, (kind, text) in enumerate(pieces):
                out.append(TextbookChunk(
                    concept_id=cid, concept_name=topic, chapter=chapter, chunk_index=i,
                    text=text, source=source, section=topic, page=None, kind=kind, topic=topic,
                ))
    return out


# ── Index rebuild ─────────────────────────────────────────────────────────────

def rebuild_index(pdf_dir: str = NCERT_PDF_DIR, verbose: bool = True) -> dict:
    """Clear the collection and ingest the learning material + every catalogued NCERT PDF."""
    from .embedder import embed_chunks
    from .vector_store import clear_collection, ingest

    pdfs = find_pdfs(pdf_dir)
    material = material_chunks()
    if not pdfs and not material:
        # Refuse to wipe the index if no source content can be found.
        raise FileNotFoundError(
            f"No NCERT PDFs in {pdf_dir} and no learning material at {LEARNING_MATERIAL_CSV}; "
            "refusing to clear the index."
        )

    all_chunks: List[TextbookChunk] = []
    for p in pdfs:
        chunks = chunk_pdf(p)
        if verbose:
            kinds = {}
            for c in chunks:
                kinds[c.kind] = kinds.get(c.kind, 0) + 1
            print(f"  {os.path.basename(p)}: {len(chunks)} chunks {kinds}")
        all_chunks.extend(chunks)
    if verbose:
        kinds = {}
        for c in material:
            kinds[c.kind] = kinds.get(c.kind, 0) + 1
        print(f"  learning material: {len(material)} chunks over "
              f"{len({c.topic for c in material})} topics {kinds}")
    all_chunks.extend(material)

    clear_collection()
    for i in range(0, len(all_chunks), 64):
        ingest(embed_chunks(all_chunks[i:i + 64]))

    return {
        "pdfs": [os.path.basename(p) for p in pdfs],
        "material_topics": len({c.topic for c in material}),
        "chunks_ingested": len(all_chunks),
    }
