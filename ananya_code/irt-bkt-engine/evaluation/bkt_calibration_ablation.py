"""
Ablation: why is portal topic-level BKT overconfident?  Same simulated students
as concept_vs_topic_bkt.py (real item bank from dev.db). BKT math is
re-implemented here with switches; the sanity line checks that the variant the
portal now uses ("attempt", "irt", D=1) reproduces the real engine exactly.
Before the fix, the "previous" variant reproduced the old engine to 4 decimals.

Usage (from ananya_code/irt-bkt-engine):
  venv/bin/python evaluation/bkt_calibration_ablation.py [dev.db] [irt-bkt-engine dir]
Takes about 1 minute.

Switches
  learn:    'item'    P(T) after every question (previous engine)
            'attempt' P(T) once between attempts (no learning mid-quiz)
  emission: 'engine'  guess/slip from parameters.derive_p_g/s_from_irt (previous)
            'irt'     P(correct|known) = P3PL(theta+D), P(correct|not known) = P3PL(theta-D)
"""
import math
import random
import sqlite3
import sys
from collections import defaultdict

from pathlib import Path

_ENGINE = Path(__file__).resolve().parent.parent  # ananya_code/irt-bkt-engine
_DEFAULT_DB = _ENGINE.parent.parent / "tanya_code" / "capstone-quiz-portal" / "backend" / "prisma" / "dev.db"
DB = sys.argv[1] if len(sys.argv) > 1 else str(_DEFAULT_DB)
ENGINE = sys.argv[2] if len(sys.argv) > 2 else str(_ENGINE)
sys.path.insert(0, ENGINE)
sys.path.insert(0, ENGINE + "/bkt-engine")
from adaptive_service.bkt_mastery import BktObservation, BktPrior, update_topic_mastery  # noqa: E402
from bkt import derive_p_g_from_irt, derive_p_s_from_irt, derive_p_t_from_difficulty, seed_p_l0_from_irt  # noqa: E402

N_STUDENTS, ATTEMPTS, ITEMS, LEARN, THETA_SE, SIGMA_C = 200, 2, 10, 0.08, 0.3, 0.5

con = sqlite3.connect(f"file:{DB}?mode=ro", uri=True)
rows = con.execute("""
  select q.id, z.topicId, t.createdAt, q.irtA, q.irtB, coalesce(q.irtC, 0.25), c.code
  from Question q join Quiz z on z.id = q.quizId join Topic t on t.id = z.topicId
  join QuestionConcept qc on qc.questionId = q.id and qc.isPrimary
  join Concept c on c.id = qc.conceptId""").fetchall()
by_topic, order = defaultdict(list), {}
for qid, tid, tc, a, b, c, code in rows:
    by_topic[tid].append(dict(qid=qid, a=a, b=b, c=c, concept=code))
    order[tid] = tc
topics = sorted(by_topic, key=order.get)
concepts = sorted({r[6] for r in rows})

sig = lambda x: 1 / (1 + math.exp(-x))
p3 = lambda th, it: it["c"] + (1 - it["c"]) * sig(it["a"] * (th - it["b"]))


def simulate(seed, gen="irt", sigma_c=SIGMA_C):
    """Fixed response data so every variant sees identical students."""
    rng = random.Random(seed)
    data = []
    for s in range(N_STUDENTS):
        theta = rng.gauss(0, 1)
        delta = {k: rng.gauss(0, sigma_c) for k in concepts}
        practice = defaultdict(int)
        for t in topics:
            pool = by_topic[t][:]
            rng.shuffle(pool)
            mb = sum(it["b"] for it in by_topic[t]) / len(by_topic[t])
            known = rng.random() < sig(1.7 * (theta - mb))  # classic BKT student: knows the topic or not
            for att in range(ATTEMPTS):
                if gen == "bkt" and att > 0 and not known:
                    known = rng.random() < 0.15  # learns between attempts
                chosen = pool[att * ITEMS:(att + 1) * ITEMS]
                ans = []
                for it in chosen:
                    if gen == "bkt":
                        y = rng.random() < (0.9 if known else 0.25)
                    else:
                        y = rng.random() < p3(theta + delta[it["concept"]] + LEARN * practice[it["concept"]], it)
                    practice[it["concept"]] += 1
                    ans.append((it, y))
                data.append((s, t, att, theta + rng.gauss(0, THETA_SE), ans, theta))
    return data


def run(data, learn, emission, D=1.0):
    preds, ys = [], []
    state = {}
    final = {}
    for s, t, att, th, ans, true_theta in data:
        key = (s, t)
        items = [it for it, _ in ans]
        mean_b = sum(it["b"] for it in items) / len(items)
        pT = derive_p_t_from_difficulty(mean_b)
        if key not in state:
            state[key] = seed_p_l0_from_irt(th, [it["b"] for it in items], 0, 0, theta_se=THETA_SE)
        elif learn == "attempt":
            state[key] = state[key] + (1 - state[key]) * pT  # learning between attempts
        pL = state[key]
        for it, y in ans:
            if emission == "engine":
                g = derive_p_g_from_irt(th, it["b"], it["a"], c=it["c"])
                sl = derive_p_s_from_irt(th, it["b"], it["a"], c=it["c"])
            else:
                g = p3(th - D, it)
                sl = 1 - p3(th + D, it)
            p = pL * (1 - sl) + (1 - pL) * g
            preds.append(p)
            ys.append(1 if y else 0)
            post = pL * (1 - sl) / p if y else pL * sl / (1 - p)
            pL = post + (1 - post) * pT if learn == "item" else post
            pL = min(max(pL, 0.001), 0.999)
        state[key] = pL
        final[key] = (pL, true_theta)
    pc = [min(max(x, 1e-6), 1 - 1e-6) for x in preds]
    n = len(ys)
    pos = sorted(pc)
    # AUC via ranks
    idx = sorted(range(n), key=lambda i: pc[i])
    ranks = [0.0] * n
    i = 0
    while i < n:
        j = i
        while j < n and pc[idx[j]] == pc[idx[i]]:
            j += 1
        for k in range(i, j):
            ranks[idx[k]] = (i + j + 1) / 2
        i = j
    npos = sum(ys)
    auc = (sum(r for r, y in zip(ranks, ys) if y) - npos * (npos + 1) / 2) / (npos * (n - npos))
    ll = -sum(y * math.log(x) + (1 - y) * math.log(1 - x) for y, x in zip(ys, pc)) / n
    # calibration error: mean |pred - obs| over 10 equal-count bins
    bins = [idx[k * n // 10:(k + 1) * n // 10] for k in range(10)]
    ece = sum(abs(sum(pc[i] for i in b) / len(b) - sum(ys[i] for i in b) / len(b)) * len(b) for b in bins) / n
    strong = [pl for pl, tt in final.values() if tt > 1]
    weak = [pl for pl, tt in final.values() if tt < -1]
    return dict(auc=auc, ll=ll, mean=sum(pc) / n, obs=npos / n, ece=ece,
                strong_m=sum(p >= 0.95 for p in strong) / max(1, len(strong)),
                weak_m=sum(p >= 0.95 for p in weak) / max(1, len(weak)))


def engine_check(data):
    """Mean prediction from the real engine for the current-config variant."""
    preds, state = [], {}
    for s, t, att, th, ans, _ in data[:400]:
        obs = [BktObservation(it["qid"], y, it["a"], it["b"], it["c"], None) for it, y in ans]
        r = update_topic_mastery(student_id=str(s), topic_id=t, theta=th, observations=obs,
                                 prior=state.get((s, t)), theta_se=THETA_SE)
        state[(s, t)] = BktPrior(r.p_known, r.attempt_count, r.correct_count)
        preds += [st.p_known_before * (1 - st.p_slip) + (1 - st.p_known_before) * st.p_guess for st in r.steps]
    return sum(preds) / len(preds), preds


data = simulate(1)
eng_mean, eng_preds = engine_check(data)
mine = run(data[:400], "attempt", "irt", 1.0)
print(f"sanity: real engine mean pred {eng_mean:.4f} vs re-implementation of its setting {mine['mean']:.4f}\n")

VARIANTS = [
    ("previous (before the fix)", "item", "engine", 1.0),
    ("learn between attempts only", "attempt", "engine", 1.0),
    ("IRT emission, learn/item, D=1", "item", "irt", 1.0),
    ("IRT emission + learn/attempt D=0.5", "attempt", "irt", 0.5),
    ("IRT emission + learn/attempt D=1.0 (now)", "attempt", "irt", 1.0),
]
for gen, sc in [("irt", 0.0), ("irt", 0.5), ("irt", 1.0), ("bkt", 0.0)]:
    print(f"\n== students: {gen}{'' if gen == 'bkt' else f', sigma_c={sc}'}")
    print(f"{'variant':<42} {'AUC':>6} {'logloss':>8} {'calib':>6} {'pred':>6} {'obs':>6} | {'strong mastered':>15} {'weak mastered':>13}")
    datasets = [simulate(seed, gen, sc) for seed in (1, 2, 3)]
    for name, learn, em, D in VARIANTS:
        rs = [run(d, learn, em, D) for d in datasets]
        a = lambda k: sum(r[k] for r in rs) / 3
        print(f"{name:<42} {a('auc'):6.3f} {a('ll'):8.3f} {a('ece'):6.3f} {a('mean'):6.3f} {a('obs'):6.3f} | "
              f"{a('strong_m'):15.0%} {a('weak_m'):13.0%}")
