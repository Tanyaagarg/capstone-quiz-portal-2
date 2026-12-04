"""
Does concept-level BKT beat topic-level BKT?  Simulation on the portal's real
item bank (176 Electricity/Magnetism questions, their IRT a/b/c and concept
tags from dev.db) using the portal's real BKT engine (adaptive_service/bkt_mastery.py).

Simulated students (not BKT-generated, to avoid favouring either model):
  ability on concept k = theta + delta_k,   delta_k ~ N(0, sigma_c)
  P(correct) = c + (1-c) * sigmoid(a * (ability_k - b))
  each practised item raises ability on its concept by LEARN (small learning)
sigma_c = 0  -> no within-topic structure (topic-level should be as good)
sigma_c > 0  -> students have concept-specific strengths/gaps

Protocol per student: topics in curriculum order, 2 attempts per topic, 10 items
per attempt drawn without replacement from the topic's 22. Both models see the
same responses; each attempt is sent to the engine exactly as the portal does
(topic model: all answers under the topic; concept model: answers grouped by
primary concept). Predictions come from the engine's per-step p_known_before,
p_guess, p_slip:  P(correct) = pL(1-s) + (1-pL)g.

Usage (from ananya_code/irt-bkt-engine):
  venv/bin/python evaluation/concept_vs_topic_bkt.py [dev.db] [irt-bkt-engine dir]
Requires questions tagged with concepts (QuestionConcept). Takes about 10 s.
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
from adaptive_service.bkt_mastery import BktObservation, BktPrior, update_topic_mastery  # noqa: E402

N_STUDENTS = 200
ATTEMPTS_PER_TOPIC = 2
ITEMS_PER_ATTEMPT = 10
LEARN = 0.08
THETA_SE = 0.3  # the portal passes an IRT estimate of theta, not the truth

con = sqlite3.connect(f"file:{DB}?mode=ro", uri=True)
items = con.execute("""
  select q.id, z.topicId, t.createdAt, q.irtA, q.irtB, coalesce(q.irtC, 0.25), c.code
  from Question q join Quiz z on z.id = q.quizId join Topic t on t.id = z.topicId
  join QuestionConcept qc on qc.questionId = q.id and qc.isPrimary
  join Concept c on c.id = qc.conceptId
""").fetchall()
by_topic = defaultdict(list)
topic_order = {}
for qid, tid, tcreated, a, b, c, code in items:
    by_topic[tid].append(dict(qid=qid, a=a, b=b, c=c, concept=code))
    topic_order[tid] = tcreated
topics = sorted(by_topic, key=lambda t: topic_order[t])
concepts = sorted({it["concept"] for t in topics for it in by_topic[t]})


def sigmoid(x):
    return 1 / (1 + math.exp(-x))


def auc(y, p):
    pos = [pi for yi, pi in zip(y, p) if yi]
    neg = [pi for yi, pi in zip(y, p) if not yi]
    pairs = sorted([(pi, 1) for pi in pos] + [(pi, 0) for pi in neg])
    # rank-sum (Mann-Whitney) with ties averaged
    ranks, i = {}, 0
    rank_sum = 0.0
    while i < len(pairs):
        j = i
        while j < len(pairs) and pairs[j][0] == pairs[i][0]:
            j += 1
        r = (i + j + 1) / 2
        rank_sum += r * sum(1 for k in range(i, j) if pairs[k][1] == 1)
        i = j
    return (rank_sum - len(pos) * (len(pos) + 1) / 2) / (len(pos) * len(neg))


def spearman(x, y):
    def rank(v):
        order = sorted(range(len(v)), key=lambda i: v[i])
        r = [0.0] * len(v)
        for pos, i in enumerate(order):
            r[i] = pos
        return r
    rx, ry = rank(x), rank(y)
    mx, my = sum(rx) / len(rx), sum(ry) / len(ry)
    num = sum((a - mx) * (b - my) for a, b in zip(rx, ry))
    den = math.sqrt(sum((a - mx) ** 2 for a in rx) * sum((b - my) ** 2 for b in ry))
    return num / den if den else 0.0


def run(sigma_c, seed):
    rng = random.Random(seed)
    preds = {"topic": [], "concept": [], "irt": []}
    ys = []
    within_topic_rho = []  # concept model: does it rank a student's concepts right?
    for s in range(N_STUDENTS):
        theta = rng.gauss(0, 1)
        delta = {k: rng.gauss(0, sigma_c) for k in concepts}
        practice = defaultdict(int)
        state_topic, state_concept = {}, {}
        for t in topics:
            pool = by_topic[t][:]
            rng.shuffle(pool)
            for att in range(ATTEMPTS_PER_TOPIC):
                chosen = pool[att * ITEMS_PER_ATTEMPT:(att + 1) * ITEMS_PER_ATTEMPT]
                obs, truth = [], {}
                for it in chosen:
                    ability = theta + delta[it["concept"]] + LEARN * practice[it["concept"]]
                    p = it["c"] + (1 - it["c"]) * sigmoid(it["a"] * (ability - it["b"]))
                    y = rng.random() < p
                    practice[it["concept"]] += 1
                    obs.append(BktObservation(it["qid"], y, it["a"], it["b"], it["c"], 30))
                    truth[it["qid"]] = (y, it["concept"])
                theta_hat = theta + rng.gauss(0, THETA_SE)

                # topic model: one call with all answers
                r = update_topic_mastery(student_id=str(s), topic_id=t, theta=theta_hat,
                                         observations=obs, prior=state_topic.get(t), theta_se=THETA_SE)
                state_topic[t] = BktPrior(r.p_known, r.attempt_count, r.correct_count)
                p_topic = {st.question_id: st.p_known_before * (1 - st.p_slip) + (1 - st.p_known_before) * st.p_guess
                           for st in r.steps}

                # concept model: one call per primary concept, answers in order
                groups = defaultdict(list)
                for o in obs:
                    groups[truth[o.question_id][1]].append(o)
                p_concept = {}
                for k, g in groups.items():
                    rk = update_topic_mastery(student_id=str(s), topic_id=k, theta=theta_hat,
                                              observations=g, prior=state_concept.get(k), theta_se=THETA_SE)
                    state_concept[k] = BktPrior(rk.p_known, rk.attempt_count, rk.correct_count)
                    for st in rk.steps:
                        p_concept[st.question_id] = st.p_known_before * (1 - st.p_slip) + (1 - st.p_known_before) * st.p_guess

                for o in obs:
                    preds["irt"].append(o.irt_c + (1 - o.irt_c) * sigmoid(o.irt_a * (theta_hat - o.irt_b)))
                    ys.append(1 if truth[o.question_id][0] else 0)
                    preds["topic"].append(p_topic[o.question_id])
                    preds["concept"].append(p_concept[o.question_id])

            # diagnosis: within this topic, rank concepts by estimate vs true ability
            ks = sorted({it["concept"] for it in by_topic[t] if it["concept"] in state_concept})
            if len(ks) >= 3 and sigma_c > 0:
                est = [state_concept[k].p_known for k in ks]
                true = [delta[k] for k in ks]  # the student's real concept strengths
                within_topic_rho.append(spearman(est, true))

    out = {}
    for m, p in preds.items():
        pc = [min(max(x, 1e-6), 1 - 1e-6) for x in p]
        out[m] = dict(
            auc=auc(ys, pc),
            logloss=-sum(y * math.log(x) + (1 - y) * math.log(1 - x) for y, x in zip(ys, pc)) / len(ys),
            rmse=math.sqrt(sum((y - x) ** 2 for y, x in zip(ys, pc)) / len(ys)),
            mean_pred=sum(pc) / len(pc),
        )
    out["mean_y"] = sum(ys) / len(ys)
    out["rho"] = sum(within_topic_rho) / len(within_topic_rho) if within_topic_rho else float("nan")
    out["n"] = len(ys)
    return out


print(f"{len(items)} items, {len(topics)} topics, {len(concepts)} concepts with questions; "
      f"{N_STUDENTS} students x {len(topics)} topics x {ATTEMPTS_PER_TOPIC} attempts x {ITEMS_PER_ATTEMPT} items, 3 seeds\n")
print(f"{'sigma_c':>7} {'model':>8} | {'AUC':>6} {'logloss':>8} {'RMSE':>6} | {'mean pred':>9} {'observed':>8} | {'diag rho':>8}")
for sigma_c in (0.0, 0.5, 1.0):
    res = [run(sigma_c, seed) for seed in (1, 2, 3)]
    avg = lambda f: sum(f(r) for r in res) / len(res)
    for m in ("irt", "topic", "concept"):
        rho = f"{avg(lambda r: r['rho']):8.3f}" if (m == "concept" and sigma_c > 0) else f"{'':>8}"
        print(f"{sigma_c:>7} {m:>8} | {avg(lambda r: r[m]['auc']):6.3f} {avg(lambda r: r[m]['logloss']):8.3f} "
              f"{avg(lambda r: r[m]['rmse']):6.3f} | {avg(lambda r: r[m]['mean_pred']):9.3f} {avg(lambda r: r['mean_y']):8.3f} | {rho}")
    print()
