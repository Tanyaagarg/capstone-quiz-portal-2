"""
Pre-generate tutor feedback for the calibrated question bank into the shared
cache (data/tutor_state.db), so students get instant, reviewable answers and
the LLM only runs live for chat and unusual situations.

A "situation" is: question × chosen wrong option × ability band × mastery band
× explanation approach. Jobs are ordered by how often students are expected to
hit them (IRT probability of a wrong answer in that ability band), so stopping
early still covers the most useful ones. Re-running skips what is already
cached, so it can be run in slices (e.g. overnight with --max-minutes).

    python scripts/pregenerate.py --dry-run                 # plan + estimate only
    python scripts/pregenerate.py --max-minutes 480         # run for 8 hours
    python scripts/pregenerate.py --topics "Ohm's Law" --depth 2 --hints
    python scripts/pregenerate.py --coverage full --questions q_001,q_002

What is not covered (generated live on first use, then cached for everyone):
students with weak knowledge-graph prerequisites, questions outside the bank,
and chat.
"""
import argparse
import os
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
# Batch runs aren't waiting on a student: allow slow generations rather than
# falling back (the live server keeps its shorter timeout).
os.environ.setdefault("OLLAMA_TIMEOUT_S", "300")

from rag import question_bank, tutor_store            # noqa: E402
from rag.config import MASTERY_SECURE, MASTERY_WEAK    # noqa: E402
from rag.pipeline import tutor                         # noqa: E402

# Representative student per band (theta well inside each ability band).
ABILITY_THETA = {"foundational": -1.4, "intermediate": 0.0, "advanced": 1.4}
ABILITY_SHARE = {"foundational": 0.25, "intermediate": 0.5, "advanced": 0.25}
MASTERY_VALUE = {"weak": MASTERY_WEAK / 2, "developing": (MASTERY_WEAK + MASTERY_SECURE) / 2,
                 "secure": (MASTERY_SECURE + 1) / 2}
# "core" pairs each ability band with its most common mastery band.
CORE_MASTERY = {"foundational": ["weak"], "intermediate": ["developing"], "advanced": ["developing"]}
THETA_SE = 0.3


def plan_jobs(args):
    qs = question_bank.all_questions()
    if args.questions:
        wanted = {q.strip() for q in args.questions.split(",")}
        qs = [q for q in qs if q.question_id in wanted]
    if args.topics:
        wanted = {t.strip().lower() for t in args.topics.split(",")}
        qs = [q for q in qs if q.topic.lower() in wanted or q.chapter.lower() in wanted]

    jobs = []
    for q in qs:
        wrong_opts = [k for k in sorted(q.options) if k != q.correct_answer]
        for ability, theta in ABILITY_THETA.items():
            p_right = question_bank.p_correct(q, theta)
            p_wrong = 1 - p_right
            # Skip bands that almost never get this item wrong.
            if args.coverage == "core" and p_wrong < args.min_p_wrong:
                continue
            masteries = (CORE_MASTERY[ability] if args.coverage == "core"
                         else ["weak", "developing", "secure"])
            for mastery in masteries:
                base = ABILITY_SHARE[ability] * p_wrong
                for opt in wrong_opts:
                    for step in range(args.depth):
                        ladder = tutor_store.APPROACH_LADDER[ability]
                        jobs.append(dict(
                            priority=base / len(wrong_opts) * (0.3 ** step),
                            q=q, mode="feedback", answer=opt, ability=ability, mastery=mastery,
                            approach=ladder[step], failed=ladder[:step]))
                if args.include_correct:
                    jobs.append(dict(priority=ABILITY_SHARE[ability] * p_right * 0.5,
                                     q=q, mode="feedback", answer=q.correct_answer,
                                     ability=ability, mastery=mastery, approach=None, failed=[]))
                if args.hints:
                    for level in (1, 2, 3):
                        jobs.append(dict(priority=base * 0.4 / level, q=q, mode="hint", level=level,
                                         answer="", ability=ability, mastery=mastery,
                                         approach=None, failed=[]))
    jobs.sort(key=lambda j: -j["priority"])
    return jobs


def run_job(j):
    q = j["q"]
    common = dict(question_id=q.question_id, question_text=q.question_text,
                  theta=ABILITY_THETA[j["ability"]], theta_se=THETA_SE,
                  mastery_probability=MASTERY_VALUE[j["mastery"]], cache_origin="pregen")
    if j["mode"] == "hint":
        return tutor(mode="hint", hint_level=j["level"], **common)
    return tutor(mode="feedback", student_answer=j["answer"],
                 approach=j["approach"], failed_approaches=j["failed"], **common)


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--coverage", choices=["core", "full"], default="core",
                    help="core: likely band combinations only; full: every ability × mastery band")
    ap.add_argument("--depth", type=int, default=1,
                    help="explanation approaches per situation (1 = first approach on the ladder)")
    ap.add_argument("--hints", action="store_true", help="also pre-generate hint levels 1–3")
    ap.add_argument("--include-correct", action="store_true", help="also feedback for correct answers")
    ap.add_argument("--min-p-wrong", type=float, default=0.15,
                    help="core coverage: skip bands whose P(wrong) is below this")
    ap.add_argument("--topics", help="comma-separated topic or chapter names")
    ap.add_argument("--questions", help="comma-separated question ids (q_001,…)")
    ap.add_argument("--limit", type=int, help="stop after this many generated (not cached) responses")
    ap.add_argument("--max-minutes", type=float, help="stop after this many minutes")
    ap.add_argument("--dry-run", action="store_true", help="show the plan and stop")
    args = ap.parse_args()
    args.depth = max(1, min(args.depth, 5))

    jobs = plan_jobs(args)
    by_mode = {}
    for j in jobs:
        by_mode[j["mode"]] = by_mode.get(j["mode"], 0) + 1
    n_q = len({j["q"].question_id for j in jobs})
    print(f"Plan: {len(jobs)} situations over {n_q} questions {by_mode}")
    print(f"Cache file: {tutor_store.TUTOR_STATE_DB}")
    if args.dry_run:
        print("At ~30 s per generation that is about "
              f"{len(jobs) * 30 / 3600:.1f} h (already-cached situations are skipped).")
        for j in jobs[:8]:
            print(f"  {j['q'].question_id} {j['mode']:8} ans={j.get('answer') or '-':2} "
                  f"{j['ability']:12} {j['mastery']:10} {j['approach'] or '':20} p={j['priority']:.3f}")
        return

    started = time.time()
    generated = hits = offline = 0
    for i, j in enumerate(jobs, 1):
        if args.max_minutes and time.time() - started > args.max_minutes * 60:
            print("Time limit reached.")
            break
        if args.limit and generated >= args.limit:
            print("Generation limit reached.")
            break
        t0 = time.time()
        try:
            resp = run_job(j)
        except Exception as e:  # keep going; one bad row shouldn't stop an overnight run
            print(f"  ! {j['q'].question_id}: {e}")
            continue
        if resp.cached:
            hits += 1
            continue
        if not resp.used_llm:
            offline += 1
            print(f"  ~ {j['q'].question_id}: LLM failed or timed out — not cached, will retry next run")
            if offline >= 3:
                print("LLM failed 3 times in a row (offline or overloaded) — stopping.")
                break
            continue
        offline = 0
        generated += 1
        dt = time.time() - t0
        print(f"[{i}/{len(jobs)}] {j['q'].question_id} {j['mode']} ans={j.get('answer') or '-'} "
              f"{j['ability']}/{j['mastery']} {j['approach'] or ''} — {dt:.0f}s")

    mins = (time.time() - started) / 60
    print(f"\nDone in {mins:.1f} min: {generated} generated, {hits} already cached.")
    print(tutor_store.cache_stats())


if __name__ == "__main__":
    main()
