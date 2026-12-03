"""
chc_dataset.py — Phase 0: Data hygiene & column-allowlist loader for the
150-student CHC Assessment dataset.

Responsibility
--------------
Enforces strict separation between observable response data (used to fit
IRT models) and ground-truth simulation parameters (`theta`, `irt_a`,
`irt_b`, `irt_c`, `ability_band`), which must ONLY be loaded post-hoc for
parameter-recovery evaluation.

Canonical source
----------------
Use `irt_dataset_from_db_20261121_162743.csv` (150 students × 50 items =
7,500 rows, exported directly from PostgreSQL without ground-truth
columns). See `docs/DATA_PROVENANCE_CHC.md` for full provenance notes.
"""

from __future__ import annotations

import csv
from dataclasses import dataclass
from pathlib import Path
from typing import Dict, FrozenSet, List, Literal, Mapping, Optional, Tuple

import numpy as np

SkipPolicy = Literal["wrong", "missing"]

# Strict allowlist of columns that model-fitting code is permitted to read.
# Ground-truth columns (`theta`, `ability_band`, `irt_a`, `irt_b`, `irt_c`)
# and leakage-prone current-item telemetry (`marked_for_review`, `change_count`,
# `time_spent_ms`) are deliberately excluded.
ALLOWED_RESPONSE_COLUMNS: FrozenSet[str] = frozenset(
    {
        "student_synthetic_id",
        "student_db_id",
        "student_roll_no",
        "quiz_id",
        "session_id",
        "question_id",
        "question_order_index",
        "chapter",
        "is_correct",
        "is_skipped",
        "submission_status",
    }
)

REQUIRED_RESPONSE_COLUMNS: FrozenSet[str] = frozenset(
    {
        "student_db_id",
        "question_id",
        "question_order_index",
        "chapter",
        "is_correct",
        "is_skipped",
    }
)

FORBIDDEN_LEAKAGE_COLUMNS: FrozenSet[str] = frozenset(
    {"theta", "ability_band", "irt_a", "irt_b", "irt_c"}
)


@dataclass(frozen=True)
class CHCDataset:
    """Observable-only response matrix and metadata for IRT calibration.

    Attributes
    ----------
    student_ids:
        Ordered list of `student_db_id` UUIDs (length N).
    student_synthetic_ids:
        Mapping `student_db_id -> student_synthetic_id`.
    question_ids:
        Ordered list of `question_id` UUIDs sorted by `question_order_index` (length J).
    question_chapters:
        Mapping `question_id -> chapter` (CHC domain).
    question_order:
        Mapping `question_id -> 1-based question_order_index`.
    response_matrix:
        Float64 array of shape (N, J) with values in {0.0, 1.0, np.nan}.
        Under `skip_policy="wrong"`, skipped items are 0.0.
        Under `skip_policy="missing"`, skipped items are np.nan.
    skip_policy:
        Policy applied to `is_skipped == 1` rows.
    n_rows:
        Total response rows loaded.
    n_skipped:
        Number of rows with `is_skipped == 1`.
    source_path:
        Path of the CSV file loaded.
    """

    student_ids: Tuple[str, ...]
    student_synthetic_ids: Mapping[str, str]
    question_ids: Tuple[str, ...]
    question_chapters: Mapping[str, str]
    question_order: Mapping[str, int]
    response_matrix: np.ndarray
    skip_policy: SkipPolicy
    n_rows: int
    n_skipped: int
    source_path: str

    @property
    def n_students(self) -> int:
        return len(self.student_ids)

    @property
    def n_items(self) -> int:
        return len(self.question_ids)


@dataclass(frozen=True)
class CHCGroundTruth:
    """Post-hoc evaluation ground truth — NEVER passed to calibration/fitting."""

    item_a: Mapping[str, float]
    item_b: Mapping[str, float]
    item_c: Mapping[str, float]
    item_chapter: Mapping[str, str]
    student_theta: Mapping[str, float]
    student_ability_band: Mapping[str, str]


def load_chc_dataset(
    csv_path: str | Path,
    skip_policy: SkipPolicy = "wrong",
    require_clean_file: bool = False,
) -> CHCDataset:
    """Load observable responses using a strict column allowlist.

    Parameters
    ----------
    csv_path:
        Path to the response CSV (canonically `irt_dataset_from_db_*.csv`).
    skip_policy:
        `"wrong"` treats `is_skipped == 1` as 0.0; `"missing"` treats it as np.nan.
    require_clean_file:
        If True, raises ValueError if any `FORBIDDEN_LEAKAGE_COLUMNS` exist in
        the CSV header. When False (default), forbidden columns are ignored
        via the allowlist and never read into memory.
    """
    if skip_policy not in ("wrong", "missing"):
        raise ValueError(f"Unsupported skip_policy: {skip_policy!r}")

    path = Path(csv_path)
    if not path.exists():
        raise FileNotFoundError(f"Dataset file not found: {path}")

    with path.open("r", newline="", encoding="utf-8") as f:
        reader = csv.DictReader(f)
        if reader.fieldnames is None:
            raise ValueError(f"Empty CSV or missing header: {path}")

        header = set(reader.fieldnames)
        missing_req = REQUIRED_RESPONSE_COLUMNS - header
        if missing_req:
            raise ValueError(
                f"CSV {path} is missing required columns: {sorted(missing_req)}"
            )

        if require_clean_file:
            found_forbidden = FORBIDDEN_LEAKAGE_COLUMNS & header
            if found_forbidden:
                raise ValueError(
                    f"CSV {path} contains forbidden ground-truth columns: "
                    f"{sorted(found_forbidden)}. Use irt_dataset_from_db_*.csv."
                )

        allowed_present = [col for col in reader.fieldnames if col in ALLOWED_RESPONSE_COLUMNS]

        rows: List[Dict[str, str]] = []
        for raw_row in reader:
            # Physically strip all non-allowlisted columns at read time.
            rows.append({col: raw_row[col] for col in allowed_present})

    if not rows:
        raise ValueError(f"CSV {path} contains 0 data rows")

    student_synth: Dict[str, str] = {}
    q_chapters: Dict[str, str] = {}
    q_order: Dict[str, int] = {}

    for row in rows:
        sid = row["student_db_id"].strip()
        qid = row["question_id"].strip()
        if sid not in student_synth:
            student_synth[sid] = row.get("student_synthetic_id", sid).strip()
        if qid not in q_order:
            q_order[qid] = int(row["question_order_index"])
            q_chapters[qid] = row["chapter"].strip()

    student_ids = tuple(sorted(student_synth.keys()))
    question_ids = tuple(sorted(q_order.keys(), key=lambda q: (q_order[q], q)))

    s_idx = {sid: i for i, sid in enumerate(student_ids)}
    q_idx = {qid: j for j, qid in enumerate(question_ids)}

    mat = np.full((len(student_ids), len(question_ids)), np.nan, dtype=np.float64)
    n_skipped = 0

    for row in rows:
        i = s_idx[row["student_db_id"].strip()]
        j = q_idx[row["question_id"].strip()]
        if not np.isnan(mat[i, j]):
            raise ValueError(
                f"Duplicate (student_db_id, question_id) pair: "
                f"({row['student_db_id']}, {row['question_id']})"
            )
        skipped = int(row["is_skipped"]) == 1
        correct = int(row["is_correct"]) == 1
        if skipped:
            n_skipped += 1
            mat[i, j] = np.nan if skip_policy == "missing" else 0.0
        else:
            mat[i, j] = 1.0 if correct else 0.0

    return CHCDataset(
        student_ids=student_ids,
        student_synthetic_ids=student_synth,
        question_ids=question_ids,
        question_chapters=q_chapters,
        question_order=q_order,
        response_matrix=mat,
        skip_policy=skip_policy,
        n_rows=len(rows),
        n_skipped=n_skipped,
        source_path=str(path),
    )


def load_chc_ground_truth(
    item_ground_truth_csv: str | Path,
    student_metadata_csv: str | Path,
) -> CHCGroundTruth:
    """Load ground-truth item parameters and student abilities for evaluation only."""
    item_path = Path(item_ground_truth_csv)
    student_path = Path(student_metadata_csv)

    item_a: Dict[str, float] = {}
    item_b: Dict[str, float] = {}
    item_c: Dict[str, float] = {}
    item_chapter: Dict[str, str] = {}

    with item_path.open("r", newline="", encoding="utf-8") as f:
        for row in csv.DictReader(f):
            qid = row["question_id"].strip()
            item_a[qid] = float(row["irt_a"])
            item_b[qid] = float(row["irt_b"])
            item_c[qid] = float(row["irt_c"])
            item_chapter[qid] = row["chapter"].strip()

    student_theta: Dict[str, float] = {}
    student_band: Dict[str, str] = {}

    with student_path.open("r", newline="", encoding="utf-8") as f:
        for row in csv.DictReader(f):
            sid = row["student_db_id"].strip()
            student_theta[sid] = float(row["theta"])
            student_band[sid] = row["ability_band"].strip()

    return CHCGroundTruth(
        item_a=item_a,
        item_b=item_b,
        item_c=item_c,
        item_chapter=item_chapter,
        student_theta=student_theta,
        student_ability_band=student_band,
    )
