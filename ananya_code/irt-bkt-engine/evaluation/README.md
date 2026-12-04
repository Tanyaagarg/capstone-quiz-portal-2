# BKT evaluation (simulation)

Two scripts that test the portal's BKT mastery model against simulated students.
They use the **real** item bank (the 176 Electricity and Magnetism questions in
`dev.db`, with their calibrated IRT a/b/c and concept tags) and the **real**
portal BKT code (`adaptive_service/bkt_mastery.py`). Only the students'
answers are simulated: there is no real response data on these questions yet
(`dataset/results/irt_responses_150students_final.csv` covers only the 50-item
cognitive test).

Run from `ananya_code/irt-bkt-engine`:

```bash
venv/bin/python evaluation/concept_vs_topic_bkt.py        # ~10 s
venv/bin/python evaluation/bkt_calibration_ablation.py    # ~1 min
```

Both take optional `[path/to/dev.db] [path/to/irt-bkt-engine]` arguments and
open the database read-only. Results are deterministic (fixed seeds 1–3).

## Simulated students

- **IRT students**: ability on concept *k* is `theta + delta_k`, with
  `theta ~ N(0, 1)` and `delta_k ~ N(0, sigma_c)`. Answers follow the 3PL model
  of each item, and practising a concept raises ability on it slightly.
  `sigma_c` is how much a student's strength varies between concepts within a
  topic: 0 = none, 1 = strong.
- **Classic BKT students** (ablation only): each student either knows a topic
  or not, answers correctly with probability 0.9 or 0.25, and may learn
  between attempts. This is the case the old BKT settings were designed for.

Each student takes the 8 topics in curriculum order, 2 attempts per topic,
10 questions per attempt. 200 students × 3 seeds.

## Metrics

| Metric | Meaning |
|---|---|
| AUC | How well the model ranks right vs wrong answers *before* seeing them (0.5 = chance) |
| Log-loss | Accuracy of the predicted probabilities (lower is better; 0.693 = coin flip) |
| Calibration error | Mean gap between predicted and observed % correct over 10 equal-size bins |
| pred / obs | Average predicted vs actual proportion correct |
| Strong / weak mastered | Share of topics ending at P(known) ≥ 0.95 for students with θ > 1 / θ < −1 |
| Diagnosis ρ | Within a topic, Spearman correlation between concept mastery estimates and the student's true concept strengths |

A prediction is `P(known)·(1 − slip) + (1 − P(known))·guess`, taken from the
engine's state just before each answer.

## Results

### 1. Why topic BKT was overconfident (`bkt_calibration_ablation.py`)

The script re-implements the BKT arithmetic with switches. Its first line
checks that the re-implementation reproduces the real engine to 4 decimals.

IRT students, `sigma_c = 0.5`:

| Variant | AUC | Log-loss | Calib. err. | pred / obs | Strong mastered | Weak mastered |
|---|---|---|---|---|---|---|
| Previous (slip from `derive_p_s_from_irt`, learning after every question) | 0.654 | 0.705 | 0.145 | 0.72 / 0.64 | 96% | 17% |
| Learning between attempts only | 0.649 | 0.712 | 0.164 | 0.62 / 0.64 | 93% | 2% |
| 3PL emissions, learning after every question | 0.741 | 0.580 | 0.045 | 0.68 / 0.64 | 71% | 39% |
| 3PL emissions + learning between attempts, D = 0.5 | 0.750 | 0.565 | 0.030 | 0.61 / 0.64 | 29% | 0% |
| **3PL emissions + learning between attempts, D = 1.0 (current)** | **0.735** | **0.581** | **0.042** | **0.62 / 0.64** | **46%** | **5%** |

Classic BKT students:

| Variant | AUC | Log-loss | Calib. err. | Strong mastered | Weak mastered |
|---|---|---|---|---|---|
| Previous | 0.818 | 0.511 | 0.070 | 91% | 21% |
| **Current (D = 1.0)** | 0.769 | 0.567 | **0.033** | 60% | **9%** |

The main cause was a slip rate capped at about 0.15: "knows the topic" meant
near-perfect even on very hard items. Adding learning after every question
pushed mastery up during a quiz. The current setting (in
`adaptive_service/bkt_mastery.py`) is:

- `P(correct | known) = P3PL(θ + D)` and `P(correct | not known) = P3PL(θ − D)`, with D = 1
- learning (P(T)) applied once between attempts

D = 1.0 is the most robust choice across both kinds of student. D = 0.5 almost
never reaches mastery; D = 1.5 loses accuracy.

**Trade-off:** mastery at the 0.95 threshold is harder to earn. Strong students
need more than two quizzes on a topic, while weak students are far less often
marked as mastered by mistake.

### 2. Concept-level vs topic-level BKT (`concept_vs_topic_bkt.py`)

With the current setting:

| sigma_c | Model | AUC | Log-loss | pred / obs | Diagnosis ρ |
|---|---|---|---|---|---|
| 0.0 | IRT only | 0.766 | 0.551 | 0.61 / 0.64 | |
| | Topic BKT | 0.749 | 0.567 | 0.62 / 0.64 | |
| | Concept BKT | 0.755 | 0.561 | 0.62 / 0.64 | |
| 0.5 | IRT only | 0.758 | 0.559 | 0.61 / 0.64 | |
| | Topic BKT | 0.745 | 0.571 | 0.62 / 0.64 | |
| | Concept BKT | 0.753 | 0.563 | 0.62 / 0.64 | 0.21 |
| 1.0 | IRT only | 0.735 | 0.579 | 0.61 / 0.64 | |
| | Topic BKT | 0.732 | 0.584 | 0.62 / 0.64 | |
| | Concept BKT | **0.746** | **0.570** | 0.62 / 0.64 | 0.37 |

Before the fix, topic BKT scored AUC 0.67 and log-loss 0.69 in every row.

- **Concept-level BKT is at least as good as topic-level BKT in every setting**,
  and better the more students differ between concepts.
- **Its main value is diagnosis.** Topic BKT cannot tell concepts apart.
  Concept BKT ranks a student's weak concepts within a topic with ρ ≈ 0.2–0.4.
  The estimates are noisy because a 10-question attempt gives each concept
  only 1–2 answers.
- **IRT alone predicts single answers about as well as BKT.** That is
  expected here, because the simulated students are generated from IRT. BKT's
  role in the portal is a persistent per-topic and per-concept mastery state,
  with learning between attempts, rather than a better next-answer predictor.

## Limitations

- These are simulations, not observed students. They show the model behaves
  sensibly and how much each design choice matters. They do not show how
  accurate it is on real learners: re-run on real Electricity and Magnetism
  responses once they exist.
- The IRT students favour IRT-based models. The classic BKT students are there
  to check the result holds when that advantage is gone.
- Only the 8 topics with concept tags are simulated.
