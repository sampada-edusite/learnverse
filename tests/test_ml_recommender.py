"""Tests for the trained ML recommendation model (backend/ml)."""
import os
import sys
import unittest

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "backend")))

from fastapi.testclient import TestClient  # noqa: E402

from adaptive_engine import get_next_activity  # noqa: E402
from database import execute_commit, fetch_all  # noqa: E402
from main import app  # noqa: E402
from ml.curriculum import load_concepts, load_questions  # noqa: E402
from ml.features import FEATURE_NAMES, LearnerState, question_features, reference_question  # noqa: E402
from ml.model import get_model, model_status  # noqa: E402
from ml.recommender import MASTERY_READINESS, TARGET_SUCCESS, choose_activity, concept_readiness  # noqa: E402

STUDENT = "test_ml_student"


class TestMLRecommender(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.model = get_model()
        cls.questions = load_questions()
        cls.concepts = load_concepts()

    @classmethod
    def tearDownClass(cls):
        execute_commit("DELETE FROM attempts WHERE student_id LIKE 'test_ml_%'")

    def test_artifact_loaded(self):
        status = model_status()
        self.assertTrue(status["loaded"], status)
        self.assertEqual(len(self.model.coef), len(FEATURE_NAMES))

    def test_features_use_only_past(self):
        """The feature vector for an attempt must not change when that attempt is recorded later."""
        q = self.questions["Q1_C2"]
        state = LearnerState()
        before = question_features(state, q)
        self.assertEqual(before, question_features(LearnerState(), q))
        state.update(q, True)
        self.assertNotEqual(before, question_features(state, q))

    def test_predictions_adapt_to_performance(self):
        concept = self.concepts["M1.2_C1"] if "M1.2_C1" in self.concepts else next(iter(self.concepts.values()))
        qs = [q for q in self.questions.values() if q["concept_id"] == concept["concept_id"]]
        strong, weak = LearnerState(), LearnerState()
        for q in qs[:4]:
            strong.update(q, True)
            weak.update(q, False)
        r_strong = concept_readiness(self.model, strong, concept)
        r_weak = concept_readiness(self.model, weak, concept)
        r_new = concept_readiness(self.model, LearnerState(), concept)
        self.assertGreater(r_strong, r_new)
        self.assertGreater(r_new, r_weak)

    def test_harder_questions_predicted_harder(self):
        state = LearnerState()
        base = reference_question(next(iter(self.concepts.values())))
        easy = self.model.predict(state, {**base, "difficulty": "Easy"})
        hard = self.model.predict(state, {**base, "difficulty": "Hard"})
        self.assertGreater(easy, hard)

    def test_question_choice_targets_success_rate(self):
        concepts = [c for c in self.concepts.values() if c["lesson_id"] == "1.1"]
        qbc = {}
        for q in self.questions.values():
            qbc.setdefault(q["concept_id"], []).append(q)
        state = LearnerState()
        state.update(self.questions["Q1_C1"], True)
        choice = choose_activity(self.model, state, concepts, qbc)
        self.assertIsNotNone(choice)
        pool = [q for q in qbc[choice["concept_id"]] if q["question_id"] not in state.questions]
        best_gap = min(abs(self.model.predict(state, q) - TARGET_SUCCESS) for q in pool)
        self.assertAlmostEqual(abs(choice["predicted_success"] - TARGET_SUCCESS), best_gap, places=9)

    def test_engine_uses_model_and_keeps_payload(self):
        execute_commit("DELETE FROM attempts WHERE student_id = ?", (STUDENT,))
        execute_commit("INSERT INTO attempts (student_id, question_id, student_answer, is_correct) "
                       "VALUES (?, 'Q1_C2', 'x', 0), (?, 'Q2_C2', 'y', 0)", (STUDENT, STUDENT))
        activity = get_next_activity(STUDENT)
        self.assertEqual(activity["recommendation"]["engine"], "ml")
        for key in ("student_id", "action", "concept_id", "concept_name", "mastery_status", "reason", "question"):
            self.assertIn(key, activity)
        self.assertNotIn("expected_answer", activity["question"])
        self.assertEqual(activity["question"]["concept_id"], activity["concept_id"])
        rows = fetch_all("SELECT COUNT(*) FROM attempts WHERE student_id = ?", (STUDENT,))
        self.assertEqual(rows[0][0], 2, "recommending must not write attempts")

    def test_api_status_and_next_question(self):
        client = TestClient(app)
        self.assertEqual(client.get("/ml/status").json()["engine"], "ml")
        data = client.get(f"/next-question/{STUDENT}").json()
        self.assertEqual(data["recommendation"]["engine"], "ml")
        self.assertIn(data["activity_type"], ("introduce", "practice", "progress"))


def _seed(student_id, rows):
    execute_commit("DELETE FROM attempts WHERE student_id = ?", (student_id,))
    for i, (qid, ok) in enumerate(rows):
        execute_commit("INSERT INTO attempts (student_id, question_id, student_answer, is_correct, attempt_time) "
                       "VALUES (?, ?, 'x', ?, ?)", (student_id, qid, ok, f"2026-12-01 10:00:{i:02d}"))


class TestMLAdaptiveFlow(unittest.TestCase):
    """End-to-end ML behaviour through the API: cold start, different histories, the answer loop."""

    @classmethod
    def setUpClass(cls):
        cls.client = TestClient(app)
        # Same Std 1 English lesson, opposite histories.
        _seed("test_ml_strong", [("Q1_C1", 1), ("Q2_C1", 1), ("Q3_C1", 1), ("Q1_C2", 1), ("Q2_C2", 1)])
        _seed("test_ml_weak", [("Q1_C1", 0), ("Q2_C1", 0), ("Q3_C1", 0), ("Q1_C2", 0), ("Q2_C2", 0)])

    @classmethod
    def tearDownClass(cls):
        execute_commit("DELETE FROM attempts WHERE student_id LIKE 'test_ml_%'")

    def test_cold_start_new_student(self):
        data = self.client.get("/next-question/test_ml_brand_new", params={"lesson_id": "1.1"}).json()
        self.assertEqual(data["activity_type"], "introduce")
        self.assertEqual(data["recommendation"]["engine"], "ml")
        self.assertTrue(data["recommendation"]["cold_start"])
        self.assertEqual(data["question"]["difficulty"], "Easy")
        weak = self.client.get("/weak-concepts/test_ml_brand_new").json()["weak_concepts"]
        self.assertEqual(weak, [])

    def test_different_histories_get_different_predictions(self):
        strong = self.client.get("/mastery/test_ml_strong/C1").json()
        weak = self.client.get("/mastery/test_ml_weak/C1").json()
        self.assertEqual(strong["accuracy"], 100.0)  # existing accuracy fields unchanged
        self.assertGreater(strong["predicted_readiness"], weak["predicted_readiness"])
        weak_list = self.client.get("/weak-concepts/test_ml_weak").json()["weak_concepts"]
        self.assertEqual({w["concept_id"] for w in weak_list}, {"C1", "C2"})
        for w in weak_list:  # existing fields kept, model estimate added
            for key in ("concept_name", "total_attempts", "correct_attempts", "incorrect_attempts", "accuracy",
                        "status", "predicted_readiness"):
                self.assertIn(key, w)
        # The strong learner is rated more ready on every concept; whatever the model still lists for them
        # (a hard concept with little evidence) is below MASTERY_READINESS by definition.
        weak_by_id = {w["concept_id"]: w["predicted_readiness"] for w in weak_list}
        for w in self.client.get("/weak-concepts/test_ml_strong").json()["weak_concepts"]:
            self.assertLess(w["predicted_readiness"], MASTERY_READINESS)
            self.assertGreater(w["predicted_readiness"], weak_by_id[w["concept_id"]])

    def test_recovery_is_model_driven(self):
        from recovery_engine import get_recovery_activity
        weak = get_recovery_activity("test_ml_weak", "C1")
        self.assertTrue(weak["recovery_needed"])
        self.assertEqual(weak["recommendation"]["engine"], "ml")
        self.assertLess(weak["recommendation"]["concept_readiness"], TARGET_SUCCESS)
        self.assertEqual(weak["question"]["concept_id"], "C1")
        strong = get_recovery_activity("test_ml_strong", "C1")
        self.assertFalse(strong["recovery_needed"])

    def test_answer_is_stored_and_updates_recommendation(self):
        sid = "test_ml_loop"
        _seed(sid, [])
        first = self.client.get(f"/next-question/{sid}", params={"lesson_id": "1.1"}).json()
        before = self.client.get(f"/mastery/{sid}/{first['concept_id']}").json()["predicted_readiness"]
        res = self.client.post("/answer", json={"student_id": sid, "question_id": first["question"]["question_id"],
                                                "student_answer": "definitely wrong answer", "lesson_id": "1.1"})
        self.assertEqual(res.status_code, 200)
        body = res.json()
        self.assertFalse(body["is_correct"])
        self.assertEqual(fetch_all("SELECT COUNT(*) FROM attempts WHERE student_id = ?", (sid,))[0][0], 1)
        after = self.client.get(f"/mastery/{sid}/{first['concept_id']}").json()["predicted_readiness"]
        self.assertLess(after, before, "a wrong answer must lower the model's readiness estimate")
        nxt = body["next_activity"]
        self.assertEqual(nxt["recommendation"]["engine"], "ml")
        self.assertIn(nxt["activity_type"], ("recovery", "introduce", "practice", "progress"))
        self.assertNotIn("expected_answer", str(body))

    def test_status_reports_model_and_metrics(self):
        data = self.client.get("/ml/status").json()
        self.assertTrue(data["loaded"])
        self.assertEqual(data["algorithm"], "logistic_regression")
        self.assertIn(data["data_source"], ("real", "simulated"))
        self.assertIn("auc", data["test_metrics"])

    def test_input_validation(self):
        too_many = ",".join(f"Q{i}" for i in range(600))
        self.assertEqual(self.client.get("/next-question/test_ml_v", params={"exclude": too_many}).status_code, 422)
        self.assertEqual(self.client.get("/next-question/" + "x" * 65).status_code, 422)
        self.assertEqual(self.client.post("/answer", json={"student_id": "test_ml_v", "question_id": "Q1_C1",
                                                           "student_answer": "  "}).status_code, 400)


class TestFallbacks(unittest.TestCase):
    """The rule engine is only a safety net: used when no model exists or inference fails."""

    def _patch(self, value):
        import adaptive_engine
        import recovery_engine
        import weak_concept_detector
        mods = (adaptive_engine, recovery_engine, weak_concept_detector)
        saved = [m.get_model for m in mods]
        for m in mods:
            m.get_model = value
        self.addCleanup(lambda: [setattr(m, "get_model", f) for m, f in zip(mods, saved)])

    def setUp(self):
        _seed("test_ml_fb", [("Q1_C1", 0), ("Q2_C1", 0)])
        self.addCleanup(execute_commit, "DELETE FROM attempts WHERE student_id = 'test_ml_fb'")

    def test_no_model_uses_rules(self):
        from recovery_engine import get_recovery_activity
        from weak_concept_detector import get_weak_concepts
        self._patch(lambda: None)
        activity = get_next_activity("test_ml_fb")
        self.assertEqual(activity["recommendation"]["engine"], "rules")
        self.assertIsNotNone(activity["question"])
        self.assertEqual(get_recovery_activity("test_ml_fb", "C1")["recommendation"]["engine"], "rules")
        self.assertNotIn("predicted_readiness", get_weak_concepts("test_ml_fb")[0])

    def test_failing_model_falls_back(self):
        class Broken:
            version, data_source = "broken", "none"

            def predict(self, *a, **k):
                raise RuntimeError("boom")

        from recovery_engine import get_recovery_activity
        from weak_concept_detector import get_weak_concepts
        self._patch(lambda: Broken())
        self.assertEqual(get_next_activity("test_ml_fb")["recommendation"]["engine"], "rules")
        rec = get_recovery_activity("test_ml_fb", "C1")
        self.assertEqual(rec["recommendation"]["engine"], "rules")
        self.assertTrue(rec["recovery_needed"])
        self.assertEqual(get_weak_concepts("test_ml_fb")[0]["concept_id"], "C1")


class TestTrainingPipeline(unittest.TestCase):
    """Training helpers (needs the training extras: numpy, scikit-learn)."""

    @classmethod
    def setUpClass(cls):
        try:
            import ml.train as train
        except ImportError as exc:  # pragma: no cover
            raise unittest.SkipTest(f"training dependencies not installed: {exc}")
        cls.train = train

    def test_metrics_include_classification_report(self):
        import numpy as np
        y = np.array([1, 1, 0, 0, 1, 0])
        p = np.array([0.9, 0.6, 0.4, 0.7, 0.3, 0.1])
        m = self.train.metrics(y, p)
        for key in ("auc", "log_loss", "accuracy", "precision", "recall", "f1", "confusion_matrix", "ece"):
            self.assertIn(key, m)
        cm = m["confusion_matrix"]
        self.assertEqual((cm["tp"], cm["fp"], cm["fn"], cm["tn"]), (2, 1, 1, 2))
        self.assertAlmostEqual(m["precision"], 2 / 3, places=3)
        self.assertAlmostEqual(m["recall"], 2 / 3, places=3)

    def test_split_is_by_learner(self):
        rows = [{"student_id": f"s{i % 40}"} for i in range(400)]
        tr, va, te = self.train.split_students(rows)
        self.assertFalse(tr & va or tr & te or va & te)
        self.assertEqual(len(tr | va | te), 40)

    def test_fixtures_never_count_as_real_learners(self):
        questions = load_questions()
        _seed("test_ml_fixture", [("Q1_C1", 1)])
        self.addCleanup(execute_commit, "DELETE FROM attempts WHERE student_id = 'test_ml_fixture'")
        self.assertFalse(any(r["student_id"].startswith(("test_", "e2e_")) for r in self.train.real_rows(questions)))


if __name__ == "__main__":
    unittest.main()
