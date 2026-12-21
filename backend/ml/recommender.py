"""Turn model predictions into the next learning activity.

Two quantities come from the trained model:

* concept readiness - predicted P(correct) on a reference Medium, non-guessable question of the
  concept. It is the model's estimate of how well the learner knows the concept *now*, taking
  recency, streaks, forgetting, sibling-skill performance and population difficulty into account
  (not just raw accuracy).
* question success  - predicted P(correct) for each concrete candidate question.

Policy (default strategy "least_ready"):
1. A brand-new learner is introduced to the first concept in curriculum order.
2. Otherwise every practised concept competes with the next unpractised concept in curriculum
   order (the "frontier"); the one with the LOWEST predicted readiness is chosen. The model's
   readiness for an unpractised concept comes from the learner's overall and same-lesson
   performance plus the concept's learned population difficulty, so new material is introduced
   as soon as the model expects it to be more useful than more practice on a known weakness.
   Concepts below MASTERY_READINESS are labelled "practice", others "progress".
3. Inside the chosen concept, the unseen question whose predicted success is closest to
   TARGET_SUCCESS is served ("desirable difficulty": hard enough to learn from, easy enough
   to keep a young child motivated).

The legacy "weak_first" strategy (finish weak concepts before new ones, using model readiness)
is kept for comparison. In the offline policy simulation least_ready gave a clearly larger
learning gain than both weak_first and the original rule engine; see ml/README.md.

Two more decisions are model-driven in the same way:

* recovery after a wrong answer (`choose_recovery`): recovery starts when the learner's predicted
  readiness for the concept is below TARGET_SUCCESS; the question served is the one whose
  predicted success is closest to RECOVERY_TARGET (an easier, confidence-building step), and the
  hint is attached when even that question is predicted below HINT_BELOW.
* concepts that need more practice (`rank_weak_concepts`): practised concepts whose predicted
  readiness is below MASTERY_READINESS, least ready first.

`choose_activity` is pure (no database access) so the same code runs in the API and in the
offline policy simulation in `ml/train.py`.
"""
from __future__ import annotations

from .features import reference_question

TARGET_SUCCESS = 0.70
MASTERY_READINESS = 0.80
FRONTIER_NEW = 1
RECOVERY_TARGET = 0.85
HINT_BELOW = 0.80


def concept_readiness(model, state, concept_meta, now=None):
    return model.predict(state, reference_question(concept_meta), now=now)


def choose_activity(model, state, concepts, questions_by_concept, exclude=None, now=None, strategy="least_ready"):
    """Pick (concept, question) for a learner.

    concepts: ordered list of concept metadata dicts in scope (curriculum order).
    questions_by_concept: concept_id -> list of question metadata dicts.
    Returns a dict or None when nothing is available.
    """
    exclude = set(exclude or ())
    readiness = {c["concept_id"]: concept_readiness(model, state, c, now) for c in concepts}

    attempted = [c for c in concepts if state.concept_attempts(c["concept_id"]) > 0]
    new = [c for c in concepts if state.concept_attempts(c["concept_id"]) == 0]
    weak = sorted((c for c in attempted if readiness[c["concept_id"]] < MASTERY_READINESS),
                  key=lambda c: readiness[c["concept_id"]])
    ready = sorted((c for c in attempted if readiness[c["concept_id"]] >= MASTERY_READINESS),
                   key=lambda c: readiness[c["concept_id"]])

    if strategy == "least_ready" and attempted:
        # Compete practised concepts against the next unpractised one(s) in curriculum order,
        # least ready first; the rest of the scope follows so the session can always continue.
        frontier = new[:FRONTIER_NEW]
        ordered = sorted(attempted + frontier, key=lambda c: readiness[c["concept_id"]])
        plan = [(c, "practice" if c in weak else "progress") for c in ordered]
        plan += [(c, "progress") for c in new[FRONTIER_NEW:]]
    elif weak:
        plan = [(c, "practice") for c in weak] + [(c, "progress") for c in new + ready]
    elif attempted:
        plan = [(c, "progress") for c in new + ready]
    else:
        plan = [(c, "introduce") for c in new]

    for concept, kind in plan:
        cid = concept["concept_id"]
        candidates = [q for q in questions_by_concept.get(cid, ()) if q["question_id"] not in exclude]
        if not candidates:
            continue
        if kind == "introduce":
            # Cold start: with no history the model cannot personalise yet, so a child's very
            # first question is always an Easy one (the model still ranks among them).
            candidates = [q for q in candidates if q.get("difficulty") == "Easy"] or candidates
        best, p = _pick_question(model, state, candidates, TARGET_SUCCESS, now=now)
        return {
            "concept_id": cid,
            "kind": kind,
            "readiness": readiness[cid],
            "predicted_success": p,
            "question": best,
            "had_weak": bool(weak),
            "any_attempted": bool(attempted),
        }
    return None


def _pick_question(model, state, questions, target, exclude=None, now=None):
    """Unseen question (else any) whose predicted success is closest to `target`; (question, p)."""
    exclude = set(exclude or ())
    candidates = [q for q in questions if q["question_id"] not in exclude]
    if not candidates:
        return None, None
    pool = [q for q in candidates if q["question_id"] not in state.questions] or candidates
    scored = [(abs(p - target), -p, q.get("sort_order", 0), q["question_id"], p, q)
              for q in pool for p in (model.predict(state, q, now=now),)]
    best = min(scored, key=lambda s: s[:4])
    return best[5], best[4]


def choose_recovery(model, state, concept_meta, questions, exclude=None, now=None):
    """Decide whether a learner who just answered wrongly needs scaffolded recovery on a concept.

    Returns {"needed", "readiness", "question", "predicted_success", "recovery_type"}.
    """
    readiness = concept_readiness(model, state, concept_meta, now)
    out = {"needed": readiness < TARGET_SUCCESS, "readiness": readiness, "question": None,
           "predicted_success": None, "recovery_type": None}
    if not out["needed"]:
        return out
    question, p = _pick_question(model, state, questions, RECOVERY_TARGET, exclude=exclude, now=now)
    if question is not None:
        out.update(question=question, predicted_success=p,
                   recovery_type="hint_support" if p < HINT_BELOW else "easier_question")
    return out


def rank_weak_concepts(model, state, concepts, now=None):
    """[(concept_meta, readiness)] for practised concepts the model rates below MASTERY_READINESS."""
    rated = [(c, concept_readiness(model, state, c, now)) for c in concepts
             if state.concept_attempts(c["concept_id"]) > 0]
    weak = [(c, r) for c, r in rated if r < MASTERY_READINESS]
    return sorted(weak, key=lambda cr: (cr[1], cr[0].get("sort_order") or 0))
