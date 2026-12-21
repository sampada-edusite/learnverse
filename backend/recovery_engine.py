"""Scaffolded recovery when a learner struggles with a concept.

Primary path (ML): the trained learner model predicts the learner's readiness for the concept.
Recovery starts when that readiness is below the recommender's target success rate; the question
served is the one the model expects the learner is most likely to manage (aiming at
ml.recommender.RECOVERY_TARGET), and its hint is attached when even that question is predicted to
be hard (recovery_type 'hint_support'; otherwise 'easier_question').

Fallback (rules, the original engine), only when no valid model is available:
Level 1 (easier_question): accuracy below the mastery threshold -> an Easy question.
Level 2 (hint_support): the last two attempts were wrong -> an Easy question with its hint.
"""
import logging
import time

from adaptive_engine import question_payload
from database import fetch_all, fetch_one
from mastery_engine import LEARNING_THRESHOLD, calculate_mastery
from ml.curriculum import concept_with_questions, load_learner_state
from ml.model import get_model
from ml.recommender import choose_recovery
from question_selector import get_question_for_mastery

log = logging.getLogger("learnverse.recovery")

ML_REASONS = {
    "hint_support": "The learning model predicts this skill is still hard, so here is an easier question with a hint.",
    "easier_question": "The learning model predicts an easier question will help rebuild confidence.",
    "none": "The learning model predicts the student is ready to continue.",
}


def _recent_results(student_id, concept_id, limit=2):
    rows = fetch_all(
        """
        SELECT a.is_correct FROM attempts a
        JOIN questions q ON q.question_id = a.question_id
        WHERE a.student_id = ? AND q.concept_id = ?
        ORDER BY a.attempt_time DESC, a.attempt_id DESC
        LIMIT ?
        """,
        (student_id, concept_id, limit),
    )
    return [bool(r[0]) for r in rows]


def _ml_recovery(model, base, student_id, concept_id, exclude):
    concept, questions = concept_with_questions(concept_id)
    if concept is None:
        return None
    decision = choose_recovery(model, load_learner_state(student_id), concept, questions,
                               exclude=exclude, now=time.time())
    recommendation = {
        "engine": "ml",
        "model_version": model.version,
        "model_data_source": model.data_source,
        "concept_readiness": round(decision["readiness"], 3),
        "predicted_success": (round(decision["predicted_success"], 3)
                              if decision["predicted_success"] is not None else None),
    }
    if not decision["needed"]:
        return {**base, "reason": ML_REASONS["none"], "recommendation": recommendation}
    question = question_payload(decision["question"]["question_id"]) if decision["question"] else None
    recovery_type = decision["recovery_type"] or "easier_question"
    return {
        **base,
        "recovery_needed": True,
        "recovery_type": recovery_type,
        "reason": ML_REASONS[recovery_type],
        "question": question,
        "hint": question.get("hint") if question and recovery_type == "hint_support" else None,
        "recommendation": recommendation,
    }


def _rule_recovery(base, student_id, concept_id, mastery, exclude):
    recent = _recent_results(student_id, concept_id)
    if len(recent) >= 2 and not any(recent):
        recovery_type = "hint_support"
        reason = "The student made repeated incorrect attempts on this concept."
    elif mastery["accuracy"] < LEARNING_THRESHOLD:
        recovery_type = "easier_question"
        reason = "Accuracy is below the mastery threshold for this concept."
    else:
        return {**base, "reason": "The student is progressing well; no recovery needed."}

    question = get_question_for_mastery(student_id, concept_id, "Needs Practice", exclude=exclude)
    return {
        **base,
        "recovery_needed": True,
        "recovery_type": recovery_type,
        "reason": reason,
        "question": question,
        "hint": question.get("hint") if question and recovery_type == "hint_support" else None,
    }


def get_recovery_activity(student_id, concept_id, exclude=None):
    concept = fetch_one("SELECT name FROM concepts WHERE concept_id = ?", (concept_id,))
    base = {"student_id": student_id, "concept_id": concept_id, "recovery_needed": False,
            "recovery_type": None, "question": None, "hint": None, "mastery": None}
    if not concept:
        return {**base, "reason": "Invalid concept ID: no such concept exists."}

    base["concept_name"] = concept[0]
    mastery = calculate_mastery(student_id, concept_id)
    base["mastery"] = mastery
    if mastery["total_attempts"] == 0:
        return {**base, "reason": "This concept has not been attempted yet."}

    model = get_model()
    fallback_reason = "model artifact unavailable"
    if model is not None:
        try:
            result = _ml_recovery(model, base, student_id, concept_id, exclude)
            if result is not None:
                return result
            fallback_reason = "concept unknown to the model"
        except Exception:  # noqa: BLE001 - recovery must keep working if inference fails
            log.exception("ML recovery failed for %s/%s; using rule fallback", student_id, concept_id)
            fallback_reason = "model prediction failed"
    result = _rule_recovery(base, student_id, concept_id, mastery, exclude)
    result["recommendation"] = {"engine": "rules", "fallback_reason": fallback_reason}
    return result
