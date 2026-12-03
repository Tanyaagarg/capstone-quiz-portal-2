"""
Inspect and curate the shared tutor cache (data/tutor_state.db).

    python scripts/tutor_cache.py stats
    python scripts/tutor_cache.py export review.csv [--question q_014] [--unreviewed]
    python scripts/tutor_cache.py import review.csv      # apply a teacher's reviewed/flagged columns
    python scripts/tutor_cache.py flag <key-prefix>      # reject: regenerated on next use
    python scripts/tutor_cache.py approve <key-prefix>
    python scripts/tutor_cache.py history <student_id>   # explanation approaches + outcomes
    python scripts/tutor_cache.py clear [--origin pregen|live]

Teacher review loop: export → teacher sets reviewed=1 or flagged=1 in the
spreadsheet → import. Flagged responses are never served again; the next
request in that situation generates a fresh one.
"""
import argparse
import csv
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from rag import tutor_store  # noqa: E402

EXPORT_COLS = ["key", "question_id", "topic", "mode", "student_answer", "is_correct", "hint_level",
               "ability", "mastery", "approach", "origin", "hits", "reviewed", "flagged",
               "question_text", "text"]


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("stats")
    ex = sub.add_parser("export")
    ex.add_argument("path")
    ex.add_argument("--question")
    ex.add_argument("--unreviewed", action="store_true")
    im = sub.add_parser("import")
    im.add_argument("path")
    for name in ("flag", "approve"):
        sub.add_parser(name).add_argument("key")
    sub.add_parser("history").add_argument("student_id")
    cl = sub.add_parser("clear")
    cl.add_argument("--origin", choices=["pregen", "live"])
    args = ap.parse_args()

    if args.cmd == "stats":
        for k, v in (tutor_store.cache_stats() or {}).items():
            print(f"{k:24} {v}")

    elif args.cmd == "export":
        where, params = ["1=1"], []
        if args.question:
            where.append("question_id=?"); params.append(args.question)
        if args.unreviewed:
            where.append("reviewed=0 AND flagged=0")
        rows = tutor_store.cache_rows(" AND ".join(where), params) or []
        with open(args.path, "w", newline="", encoding="utf-8") as f:
            w = csv.DictWriter(f, fieldnames=EXPORT_COLS, extrasaction="ignore")
            w.writeheader()
            w.writerows(rows)
        print(f"Wrote {len(rows)} responses to {args.path}")

    elif args.cmd == "import":
        n = 0
        with open(args.path, newline="", encoding="utf-8") as f:
            for row in csv.DictReader(f):
                flagged = str(row.get("flagged", "")).strip() in ("1", "true", "yes", "y")
                reviewed = str(row.get("reviewed", "")).strip() in ("1", "true", "yes", "y")
                if row.get("key") and tutor_store.cache_set_flag(row["key"], flagged=flagged, reviewed=reviewed):
                    n += 1
        print(f"Updated {n} responses.")

    elif args.cmd in ("flag", "approve"):
        ok = tutor_store.cache_set_flag(args.key, flagged=args.cmd == "flag",
                                        reviewed=args.cmd == "approve")
        print("Updated." if ok else "No response with that key.")

    elif args.cmd == "history":
        for h in tutor_store.approach_history(args.student_id) or []:
            print(f"{h['topic'][:40]:40} {h['approach']:22} {h['outcome'] or 'pending'}")

    elif args.cmd == "clear":
        print(f"Deleted {tutor_store.cache_clear(args.origin)} responses.")


if __name__ == "__main__":
    main()
