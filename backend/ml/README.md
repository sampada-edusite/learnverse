# LearnVerse ML adaptive-learning model

A trained model makes the adaptive-learning decisions. Rule logic runs only as a safety fallback,
when no valid model artifact is available or a prediction fails.

> **Important limitation: no real classroom data yet.** The shipped model
> (`artifacts/learner_model.json`, version `20261221110845-simulated`) was trained on a
> **simulated development dataset**: virtual learners working through the real curriculum.
> Its test numbers show that the pipeline works and that it beats the old rules *inside the
> simulation*. They are **not** evidence about real children. The local database holds 236 answers
> from 52 learner accounts, and most of them are QA/test traffic (see "Real-learner check"), so
> there is no usable real data to train or validate on yet. Retrain (see "Retraining") once real
> classroom data exists. The script switches to real data automatically.

## What the model predicts

For a learner and a candidate question, the model predicts **P(learner answers correctly)**.
The model is a logistic regression (knowledge-tracing style, similar in spirit to Performance
Factors Analysis). It uses 23 features computed from the learner's history *before* the question:

| Group | Features |
|---|---|
| This concept | attempts, smoothed accuracy, wrong answers, last result, last-3 accuracy, streak, evidence-weighted accuracy, hours since last practice |
| This learner overall | smoothed overall accuracy, total attempts, accuracy on sibling concepts in the lesson |
| This question | Easy / Medium / Hard, multiple choice, guess rate (1/options), seen before, last result on it |
| Content | subject, Std 1/2, learned population difficulty of the concept |

The feature code in `features.py` is shared by training and live inference, so the two cannot
drift apart. Inference is a pure-Python dot product, so the API needs no extra packages.

## Decisions driven by the model (`recommender.py`)

**Concept readiness** = predicted P(correct) on a reference Medium, non-guessable question of the
concept. It is the model's estimate of how well the learner knows the concept now.

| Decision | Where | ML behaviour | Rule fallback (no model) |
|---|---|---|---|
| Next activity / question | `adaptive_engine.get_next_activity` → `/next-question`, `/answer`, `/dashboard-summary` | Practised concepts compete with the next new concept; the **least ready** wins. Inside it, the unseen question whose predicted success is closest to **70%** is served. | weakest Needs Practice → Learning → next concept |
| Question difficulty | same | Comes from the 70% target: strong learners get Medium/Hard, struggling learners get Easy. There is no fixed difficulty table. | fixed table per mastery status |
| Recovery after a wrong answer | `recovery_engine.get_recovery_activity` → `/answer` | Starts when readiness < 70%. Serves the question predicted closest to **85%** success, and attaches the hint when that question is still predicted < 80%. | accuracy < 50% or last two answers wrong |
| Concepts that need practice | `weak_concept_detector.get_weak_concepts` → `/weak-concepts`, dashboards, quiz results | Practised concepts with readiness < **0.80**, least ready first | Needs Practice / Learning by accuracy |
| Mastery estimate | `/mastery/{student}/{concept}` | Adds `predicted_readiness` beside the accuracy-based mastery | accuracy only |

**Cold start.** A learner with no history is introduced to the first concept in curriculum order,
with an Easy question. The model still ranks among the Easy questions, and personalisation starts
from the first answer.

**Kept unchanged.** The accuracy-based mastery status (80% / 50%) is still computed and shown
everywhere (badges, progress, teacher views), so existing screens and records are unaffected.
Weak-concept items keep all their fields and add `predicted_readiness`.

**API additions (no fields removed).** `recommendation` (engine, model version, data source,
`cold_start`, `concept_readiness`, `predicted_success`) appears in `/next-question`, in the
`/answer` next activity (recovery included) and in session starts. `predicted_readiness` appears
in `/mastery` and `/weak-concepts`. `GET /ml/status` reports the engine, algorithm, dataset label
and test metrics. When the fallback runs, `recommendation.engine` is `"rules"` and includes a
`fallback_reason`.

**Loading and safety.** The model is loaded when the API starts (`main.py`) and reloaded
automatically when the artifact file changes. If it is missing or invalid, or a prediction raises,
the request is answered by the rule fallback; the learner never sees an error.

## Training data

`train.py --source auto` trains on **real** attempts once there are at least **5,000 attempts
from 50 learners**. Real means accounts in the `students` table; `test_*` / `e2e_*` fixtures are
excluded. Until then it uses the simulator in `simulate.py`. Every report and artifact carries a
`dataset_label`, so simulated data is never presented as real.

The simulator gives every virtual learner a hidden ability, learning speed, forgetting rate, slip
rate and individual strengths and gaps per concept. Every concept and question gets a hidden
difficulty seeded from its real label, and multiple-choice questions can be guessed. The model
never sees the hidden values, only answer history.

Shipped run: 600 simulated learners, 98,177 answers, positive rate 71.2%. **Learners, not
attempts,** were split 70/15/15 into train/validation/test (420/90/90), so no learner appears in two
splits. C was chosen on validation log loss (C = 0.01). The model was then refit on train+validation
and evaluated once on the 90 held-out test learners (14,119 answers). Training is seeded and
reproducible: two runs give identical weights.

## Evaluation: held-out simulated learners

Classification threshold 0.5; positive class = "answers correctly".

| Model | ROC-AUC | Log loss | Brier | Accuracy | Precision | Recall | F1 | ECE |
|---|---|---|---|---|---|---|---|---|
| **Logistic regression (deployed)** | **0.767** | **0.517** | **0.171** | **0.747** | **0.770** | **0.904** | **0.831** | **0.016** |
| Gradient boosting (comparison) | 0.772 | 0.512 | 0.169 | 0.755 | 0.776 | 0.906 | 0.836 | 0.007 |
| Old rule signal (concept accuracy so far) | 0.672 | 0.620 | 0.216 | 0.668 | 0.738 | 0.802 | 0.769 | 0.125 |
| Question difficulty/type only | 0.648 | 0.590 | 0.201 | 0.699 | 0.735 | 0.880 | 0.801 | 0.022 |
| Global average | 0.500 | 0.622 | 0.215 | 0.689 | 0.689 | 1.000 | 0.816 | 0.027 |

Confusion matrix of the deployed model (test learners): TN 1,761 · FP 2,633 · FN 935 · TP 8,790.
Most errors are false positives, because the model predicts "correct" for borderline answers in a
dataset where 71% of answers are correct. The recommender uses the probabilities rather than
the 0.5 cut-off, which is why calibration (ECE 0.016) matters more here than accuracy.

Gradient boosting is only marginally better, so the simpler logistic regression is deployed. It
needs no runtime dependencies, its weights are transparent, and it is well calibrated. The
pure-Python inference matches scikit-learn (max difference < 1e-9, checked on every run).

Largest standardised weights: overall accuracy (+0.54), practice on the concept (+0.42), concept
population difficulty (+0.35), Hard question (−0.32), Easy question (+0.28), wrong answers on the
concept (−0.15).

### Real-learner check

The 236 real-account answers were never used for training, so they serve as an external test:

| Model | ROC-AUC (95% CI, learner bootstrap) | Log loss | Mean predicted vs observed |
|---|---|---|---|
| Logistic regression (deployed) | 0.53 (0.42–0.65) | 0.836 | 0.64 vs 0.41 |
| Old rule signal | 0.56 | 0.678 | 0.47 vs 0.41 |

On this data the model is no better than chance and over-predicts success. **This does not measure
the model on children.** Inspection shows the local data is mostly automated QA traffic. 20 of 52
accounts never answered correctly. Answers such as `zzz`, or the first multiple-choice option
picked every time, make up about half of all answers. Every training run reports this check,
including the count of accounts with no correct answer, so the same test becomes meaningful once
real classroom data exists.

### Policy simulation (does it recommend better?)

300 fresh simulated learners each got 10 practice questions in one lesson from each policy (same
learner and lesson, so the comparison is paired). The score is the expected post-test score on the
lesson's questions.

| Policy | Mean learning gain | Practice success rate |
|---|---|---|
| **ML (deployed)** | **0.171 ± 0.006** | 66.3% |
| Original rules | 0.164 ± 0.005 | 69.8% |
| Random questions | 0.170 ± 0.006 | 66.4% |

ML minus rules: **+0.007 ± 0.001**, better for 67% of learners. A small but clear gain over the old
rules in this simulation. ML ties random selection there, because with only about 12 questions per
lesson, spreading practice widely already works well.

### Known behaviour changes vs the old rules

* A learner with 3/4 correct on an easy concept may move on to the next concept (the model judges
  them ready) instead of staying on it because 75% < 80%.
* A concept the model knows is hard (e.g. Rhyming Words) can stay in "practise next" after 2/2
  correct, since two answers are too little evidence. Its mastery badge still reads "Mastered",
  because that badge is accuracy-based.
* Between two weak concepts, the model may rank the one with higher raw accuracy first if that
  concept is much harder in general.
* After a wrong answer, a learner the model still rates as ready (≥ 70%) continues with the normal
  recommendation instead of a recovery question. A learner rated below 70% gets recovery even when
  their accuracy is above 50%.

Tests that hard-coded the old thresholds check the ML invariant when a model is loaded and the
original rule behaviour when it is not. Both modes pass.

## Retraining

```bash
cd backend
python -m pip install -r ml/requirements-train.txt
python -m ml.train                  # auto: real data if enough, else the simulated development dataset
python -m ml.train --source real    # refuse to train unless enough real data exists
```

The script only reads the database. It writes `artifacts/learner_model.json` and
`artifacts/evaluation.json`, and the running API picks up a new model file automatically. To train
on production data, run it with `TURSO_DATABASE_URL` / `TURSO_AUTH_TOKEN` set (read-only use).
Compare the new `evaluation.json`, especially `real_data_check`, with the tables above before
committing a retrained model.
