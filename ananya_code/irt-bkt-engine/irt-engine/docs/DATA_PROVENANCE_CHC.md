# CHC 150-Student Dataset — Data Provenance & Hygiene Notes

## Canonical Fitting Source

- **Canonical file:** `irt_dataset_from_db_20261121_162743.csv` (150 students × 50 questions = 7,500 rows).
- **Why canonical:** Exported directly from the portal PostgreSQL database (`validation_report_20261121_162743.json`: 150/150 submitted sessions, 0 failed, 0 expired, 0 duplicate answers, 0 missing `is_correct` values). Crucially, it contains **no** ground-truth simulation columns (`theta`, `irt_a`, `irt_b`, `irt_c`, `ability_band`).
- **Enforced in code:** `irt/chc_dataset.py` uses `ALLOWED_RESPONSE_COLUMNS` to physically strip any non-allowlisted columns at CSV read time, and supports `require_clean_file=True` to reject files containing `FORBIDDEN_LEAKAGE_COLUMNS`.

## Discrepancy: 147 vs. 150 Students

- `load_metrics_20261121_161959.json` and `student_responses_20261121_161959.csv` reflect the initial load run: 150 attempted, **147** completed (`failed_registrations = 3`, `total_response_records = 7,350`).
- `irt_dataset_from_db_20261121_162743.csv`, `irt_responses_150students_final.csv`, and `student_metadata_150students_final.csv` contain all **150** students (adding `syn_0021`, `syn_0053`, and `syn_0060`, totaling 7,500 rows), with 266 rows differing in `time_spent_ms` relative to the earlier export.
- All IRT calibration uses `irt_dataset_from_db_20261121_162743.csv`; `irt_ground_truth_20261121_161959.csv` and `student_metadata_150students_final.csv` are loaded **only** post-hoc via `load_chc_ground_truth()` for parameter-recovery evaluation.

## Telemetry & Skip Policy Notes

- `marked_for_review == 1` on exactly the 275 skipped rows (`is_skipped == 1`).
- `change_count == 0` on exactly the 275 skipped rows.
- `time_spent_ms` minimum is 2,024 ms (injected per-question durations), so current-item telemetry is **excluded** from `ALLOWED_RESPONSE_COLUMNS` to prevent skip-flag leakage.
- `load_chc_dataset()` supports both `skip_policy="wrong"` (default: `is_skipped == 1` scored as `0.0`) and `skip_policy="missing"` (`is_skipped == 1` treated as `np.nan` / unobserved in MML likelihood).
