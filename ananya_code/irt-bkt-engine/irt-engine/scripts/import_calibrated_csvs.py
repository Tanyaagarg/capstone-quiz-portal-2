"""
import_calibrated_csvs.py — Imports calibrated_questions.csv and learning_material.csv
into Prisma SQLite (dev.db) and merges the calibrated (a, b, c) parameters
into irt-engine/data/item_bank_chc_v1.json.
"""

from __future__ import annotations

import csv
import json
import sqlite3
import uuid
from datetime import datetime, timezone
from pathlib import Path

QUESTIONS_CSV = Path("/Users/ananya/Downloads/files/calibrated_questions.csv")
MATERIAL_CSV = Path("/Users/ananya/Downloads/files/learning_material.csv")

ROOT = Path(__file__).resolve().parents[4]
DB_PATH = ROOT / "tanya_code" / "capstone-quiz-portal" / "backend" / "prisma" / "dev.db"
BANK_PATH = ROOT / "ananya_code" / "irt-bkt-engine" / "irt-engine" / "data" / "item_bank_chc_v1.json"


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def main() -> None:
    with MATERIAL_CSV.open("r", newline="", encoding="utf-8") as f:
        materials = list(csv.DictReader(f))
    with QUESTIONS_CSV.open("r", newline="", encoding="utf-8") as f:
        questions = list(csv.DictReader(f))

    conn = sqlite3.connect(str(DB_PATH))
    cur = conn.cursor()
    ts = now_iso()

    chapter_ids: dict[str, str] = {}
    topic_ids: dict[tuple[str, str], str] = {}

    # 1. Upsert Chapters, Topics, TopicContent
    for row in materials:
        ch_name = row["chapter"].strip()
        tp_name = row["topic"].strip()

        if ch_name not in chapter_ids:
            cur.execute("SELECT id FROM Chapter WHERE name = ?", (ch_name,))
            found = cur.fetchone()
            if found:
                chapter_ids[ch_name] = found[0]
            else:
                cid = str(uuid.uuid4())
                cur.execute(
                    "INSERT INTO Chapter (id, name, createdAt, updatedAt) VALUES (?, ?, ?, ?)",
                    (cid, ch_name, ts, ts),
                )
                chapter_ids[ch_name] = cid

        ch_id = chapter_ids[ch_name]
        cur.execute("SELECT id FROM Topic WHERE name = ? AND chapterId = ?", (tp_name, ch_id))
        found_t = cur.fetchone()
        if found_t:
            tp_id = found_t[0]
        else:
            tp_id = str(uuid.uuid4())
            cur.execute(
                "INSERT INTO Topic (id, name, chapterId, createdAt, updatedAt) VALUES (?, ?, ?, ?, ?)",
                (tp_id, tp_name, ch_id, ts, ts),
            )
        topic_ids[(ch_name, tp_name)] = tp_id

        cur.execute("SELECT id FROM TopicContent WHERE topicId = ?", (tp_id,))
        if cur.fetchone():
            cur.execute(
                "UPDATE TopicContent SET learnText = ?, notes = ?, examples = ?, formula = ?, updatedAt = ? WHERE topicId = ?",
                (row["learn_text"], row["notes"], row["examples"], row["formula"], ts, tp_id),
            )
        else:
            cur.execute(
                "INSERT INTO TopicContent (id, topicId, learnText, notes, examples, formula, createdAt, updatedAt) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                (str(uuid.uuid4()), tp_id, row["learn_text"], row["notes"], row["examples"], row["formula"], ts, ts),
            )

    # 2. Create one Full 48-Question Calibrated Assessment Quiz (for full 4-domain IRT + gap testing)
    first_topic_id = next(iter(topic_ids.values()))
    full_quiz_title = "Full Calibrated 4-Domain Assessment (48 Questions)"
    cur.execute("SELECT id FROM Quiz WHERE title = ?", (full_quiz_title,))
    found_q = cur.fetchone()
    if found_q:
        full_quiz_id = found_q[0]
    else:
        full_quiz_id = str(uuid.uuid4())
        cur.execute(
            "INSERT INTO Quiz (id, title, description, topicId, duration, isActive, shuffle, difficulty, createdAt, updatedAt) VALUES (?, ?, ?, ?, ?, 1, 0, ?, ?, ?)",
            (
                full_quiz_id,
                full_quiz_title,
                "Calibrated 3PL assessment spanning Electricity, Magnetic Effects, Light & Optics, and Fluid Intelligence (Gf).",
                first_topic_id,
                3600,
                "MEDIUM",
                ts,
                ts,
            ),
        )

    # 3. Upsert Questions into Full Quiz
    for q in questions:
        qid = q["question_id"].strip()
        cur.execute("SELECT id FROM Question WHERE id = ?", (qid,))
        if cur.fetchone():
            cur.execute(
                "UPDATE Question SET quizId = ?, text = ?, optionA = ?, optionB = ?, optionC = ?, optionD = ?, correctAnswer = ?, difficulty = ?, updatedAt = ? WHERE id = ?",
                (
                    full_quiz_id,
                    q["question_text"],
                    q["option_a"],
                    q["option_b"],
                    q["option_c"],
                    q["option_d"],
                    q["correct_answer"].strip(),
                    q["difficulty"].strip(),
                    ts,
                    qid,
                ),
            )
        else:
            cur.execute(
                "INSERT INTO Question (id, quizId, text, optionA, optionB, optionC, optionD, correctAnswer, difficulty, createdAt, updatedAt) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    qid,
                    full_quiz_id,
                    q["question_text"],
                    q["option_a"],
                    q["option_b"],
                    q["option_c"],
                    q["option_d"],
                    q["correct_answer"].strip(),
                    q["difficulty"].strip(),
                    ts,
                    ts,
                ),
            )

    conn.commit()
    conn.close()

    # 4. Merge calibrated (a, b, c) into item_bank_chc_v1.json
    bank_data = json.loads(BANK_PATH.read_text(encoding="utf-8"))
    by_id = {it["question_id"]: it for it in bank_data["items"]}
    for idx, q in enumerate(questions, start=1):
        qid = q["question_id"].strip()
        by_id[qid] = {
            "question_id": qid,
            "a": float(q["irt_a"]),
            "b": float(q["irt_b"]),
            "c": float(q["irt_c"]),
            "a_se": 0.1,
            "b_se": 0.1,
            "chapter": q["chapter"].strip(),
            "order_index": idx,
        }
    bank_data["items"] = list(by_id.values())
    bank_data["n_items"] = len(bank_data["items"])
    BANK_PATH.write_text(json.dumps(bank_data, indent=2), encoding="utf-8")

    print(f"Imported {len(materials)} topics/materials and {len(questions)} questions into {DB_PATH.name}")
    print(f"Updated {BANK_PATH.name}: total items = {len(bank_data['items'])}")


if __name__ == "__main__":
    main()
