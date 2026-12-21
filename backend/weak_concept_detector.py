"""Find the concepts a learner is struggling with.

Primary path (ML): a practised concept needs more practice when the trained learner model rates
the learner's readiness for it below ml.recommender.MASTERY_READINESS; the list is ordered least
ready first. Readiness uses the whole answer history (recency, streaks, related skills, question
difficulty, how hard the concept is for learners in general), not just the accuracy percentage.
Every item keeps its accuracy statistics and mastery status and adds `predicted_readiness`.

Fallback (rules), only when no valid model is available: concepts whose mastery status is
'Needs Practice' or 'Learning', lowest accuracy first.
"""
import logging
import time

from database import fetch_all
from mastery_engine import status_for
from ml.curriculum import load_concepts, load_learner_state
from ml.model import get_model
from ml.recommender import rank_weak_concepts

log = logging.getLogger("learnverse.weak_concepts")


def concept_stats(student_id, lesson_ids=None):
    """Per-concept attempt statistics for concepts the student has attempted."""
    query = """
        SELECT c.concept_id, c.name, c.lesson_id, COUNT(*) AS total, COALESCE(SUM(a.is_correct), 0) AS correct,
               c.sort_order
        FROM attempts a
        JOIN questions q ON q.question_id = a.question_id
        JOIN concepts c ON c.concept_id = q.concept_id
        WHERE a.student_id = ?
    """
    params = [student_id]
    if lesson_ids is not None:
        if not lesson_ids:
            return []
        query += f" AND c.lesson_id IN ({','.join('?' * len(lesson_ids))})"
        params += list(lesson_ids)
    query += " GROUP BY c.concept_id ORDER BY c.sort_order"
    stats = []
    for concept_id, name, lesson_id, total, correct, sort_order in fetch_all(query, params):
        accuracy = round(correct / total * 100, 1) if total else 0.0
        stats.append({
            "concept_id": concept_id,
            "concept_name": name,
            "lesson_id": lesson_id,
            "total_attempts": total,
            "correct_attempts": correct,
            "incorrect_attempts": total - correct,
            "accuracy": accuracy,
            "status": status_for(accuracy, total),
            "sort_order": sort_order,
        })
    return stats


def _ml_weak_concepts(model, student_id, stats):
    concepts = load_concepts()
    if any(cid not in concepts for cid in stats):
        concepts = load_concepts(refresh=True)
    practised = [concepts[cid] for cid in stats if cid in concepts]
    ranked = rank_weak_concepts(model, load_learner_state(student_id), practised, now=time.time())
    return [{**stats[c["concept_id"]], "predicted_readiness": round(r, 3)} for c, r in ranked]


def get_weak_concepts(student_id, lesson_ids=None):
    """Practised concepts that need more practice, weakest first."""
    stats = {s["concept_id"]: s for s in concept_stats(student_id, lesson_ids)}
    weak = None
    model = get_model()
    if model is not None and stats:
        try:
            weak = _ml_weak_concepts(model, student_id, stats)
        except Exception:  # noqa: BLE001 - dashboards must keep working if inference fails
            log.exception("ML weak-concept detection failed for %s; using rule fallback", student_id)
    if weak is None:
        weak = [s for s in stats.values() if s["status"] in ("Needs Practice", "Learning")]
        weak.sort(key=lambda s: (s["accuracy"], s["sort_order"]))
    return [{k: v for k, v in s.items() if k != "sort_order"} for s in weak]
