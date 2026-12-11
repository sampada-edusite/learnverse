"""Accuracy is counted once per answered question and is the same on every screen; repeated requests are saved once."""
import os
import sys
import unittest
import uuid

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "backend")))

from fastapi.testclient import TestClient  # noqa: E402

from database import fetch_one  # noqa: E402
from main import app  # noqa: E402
from test_multi_teacher_accuracy import answer_quiz, assign_quiz  # noqa: E402
from test_teacher_platform import login_teacher, rand_mobile  # noqa: E402

client = TestClient(app)


def new_student(teacher, name):
    r = client.post("/students/register", json={"name": name, "student_class": 1, "parent_mobile": rand_mobile(),
                                                "class_code": teacher["class_code"]})
    assert r.status_code == 200, r.text
    return r.json()["student"]["student_id"]


def ref():
    return "t-" + uuid.uuid4().hex


class TestOverallAccuracy(unittest.TestCase):
    def test_overall_is_total_correct_over_total_attempted_everywhere(self):
        H, t, _ = login_teacher("Consistency Teacher")
        sid = new_student(t, "Consistency Kid")
        # practice: 1 of 2 correct
        client.post("/answer", json={"student_id": sid, "question_id": "Q1_C2", "student_answer": "hurray"})
        client.post("/answer", json={"student_id": sid, "question_id": "Q2_C2", "student_answer": "zzz"})
        hw, dhw = assign_quiz(H, "M1.2", "homework", 4)
        ts, dts = assign_quiz(H, "M1.2", "test", 6)
        _, n_hw = answer_quiz(sid, hw, dhw, 4)   # 100 %
        _, n_ts = answer_quiz(sid, ts, dts, 0)   # 0 %
        correct, total = 1 + 4 + 0, 2 + n_hw + n_ts
        expected = round(correct / total * 100, 1)
        # averaging the three category percentages would give (50 + 100 + 0) / 3 = 50.0, which is wrong
        self.assertNotEqual(expected, 50.0)

        perf = client.get(f"/students/{sid}/performance").json()["overall"]
        self.assertEqual((perf["correct"], perf["total"], perf["accuracy"]), (correct, total, expected))
        dash = client.get(f"/dashboard-summary/{sid}").json()
        self.assertEqual((dash["correct_attempts"], dash["total_attempts"], dash["overall_accuracy"]),
                         (correct, total, expected))
        me = client.get(f"/students/{sid}").json()["summary"]
        self.assertEqual((me["correct"], me["attempts"], me["accuracy"]), (correct, total, expected))
        row = next(s for s in client.get("/teacher/students", headers=H).json()["students"] if s["student_id"] == sid)
        self.assertEqual(row["summary"]["accuracy"], expected)
        detail = client.get(f"/teacher/students/{sid}/progress", headers=H).json()["summary"]
        tperf = client.get(f"/teacher/students/{sid}/performance", headers=H).json()["overall"]
        self.assertEqual(detail["accuracy"], tperf["accuracy"])

    def test_zero_attempts(self):
        H, t, _ = login_teacher("Empty Teacher")
        sid = new_student(t, "Empty Kid")
        dash = client.get(f"/dashboard-summary/{sid}").json()
        self.assertEqual((dash["total_attempts"], dash["overall_accuracy"]), (0, 0.0))
        perf = client.get(f"/students/{sid}/performance").json()
        self.assertEqual(perf["overall"]["accuracy"], 0.0)
        for kind in ("practice", "homework", "quiz", "test"):
            self.assertEqual(perf["by_type"][kind]["total"], 0)
        a = client.get("/teacher/overview", headers=H).json()["analytics"]
        self.assertIsNone(a["average_accuracy"])
        self.assertIsNone(a["quiz_average"])

    def test_class_average_is_pooled_not_average_of_percentages(self):
        H, t, _ = login_teacher("Pooled Teacher")
        s1, s2 = new_student(t, "Pooled One"), new_student(t, "Pooled Two")
        client.post("/answer", json={"student_id": s1, "question_id": "Q1_C2", "student_answer": "hurray"})  # 1/1
        for q in ("Q1_C2", "Q2_C2", "Q3_C2", "Q1_C2"):
            client.post("/answer", json={"student_id": s2, "question_id": q, "student_answer": "zzz"})        # 0/4
        a = client.get("/teacher/overview", headers=H).json()["analytics"]
        self.assertEqual(a["average_accuracy"], 20.0)  # 1 / 5, not (100 + 0) / 2

        qz, d = assign_quiz(H, "M1.2", "quiz", 4)
        answer_quiz(s1, qz, d, 4)
        answer_quiz(s2, qz, d, 1)
        a = client.get("/teacher/overview", headers=H).json()["analytics"]
        self.assertEqual(a["quiz_average"], round(5 / 8 * 100, 1))
        q = next(x for x in client.get("/teacher/quizzes", headers=H).json()["quizzes"] if x["quiz_id"] == qz)
        self.assertEqual((q["submissions"], q["average"]), (2, round(5 / 8 * 100, 1)))
        assignment = next(x for x in client.get("/teacher/assignments", headers=H).json()["assignments"]
                          if x["ref_id"] == str(qz))
        self.assertEqual((assignment["assigned"], assignment["completed"], assignment["scored"]), (2, 2, 2))

    def test_quiz_answers_are_not_counted_twice(self):
        """Quiz answers are also saved as attempts (for mastery); they must count once towards accuracy."""
        H, t, _ = login_teacher("Once Teacher")
        sid = new_student(t, "Once Kid")
        qz, d = assign_quiz(H, "M1.2", "quiz", 4)
        res, n = answer_quiz(sid, qz, d, 3)
        self.assertGreater(res["attempts_recorded"], 0)
        dash = client.get(f"/dashboard-summary/{sid}").json()
        self.assertEqual((dash["correct_attempts"], dash["total_attempts"]), (3, n))


class TestDuplicateSubmissions(unittest.TestCase):
    def test_same_answer_request_is_saved_once(self):
        _, t, _ = login_teacher("Dup Answer Teacher")
        sid = new_student(t, "Dup Answer Kid")
        body = {"student_id": sid, "question_id": "Q1_C2", "student_answer": "hurray", "client_ref": ref()}
        r1, r2 = client.post("/answer", json=body), client.post("/answer", json=body)
        self.assertEqual((r1.status_code, r2.status_code), (200, 200))
        self.assertTrue(r1.json()["is_correct"] and r2.json()["is_correct"])
        self.assertEqual(fetch_one("SELECT COUNT(*) FROM attempts WHERE student_id = ?", (sid,))[0], 1)
        # a new answer (new ref) is still saved
        client.post("/answer", json={**body, "client_ref": ref()})
        self.assertEqual(fetch_one("SELECT COUNT(*) FROM attempts WHERE student_id = ?", (sid,))[0], 2)

    def test_same_quiz_submission_is_saved_once(self):
        H, t, _ = login_teacher("Dup Quiz Teacher")
        sid = new_student(t, "Dup Quiz Kid")
        qz, d = assign_quiz(H, "M1.2", "quiz", 4)
        quiz = client.get(f"/students/{sid}/quizzes/{qz}").json()
        answers = {str(q["id"]): dq["correct_answer"] for q, dq in zip(quiz["questions"], d["questions"])}
        coins_before = client.get(f"/students/{sid}").json()["student"]["coins"]
        body = {"answers": answers, "client_ref": ref()}
        r1 = client.post(f"/students/{sid}/quizzes/{qz}/submit", json=body).json()
        r2 = client.post(f"/students/{sid}/quizzes/{qz}/submit", json=body).json()
        self.assertEqual((r1["score"], r1["accuracy"]), (r2["score"], r2["accuracy"]))
        self.assertEqual(fetch_one("SELECT COUNT(*) FROM quiz_submissions WHERE student_id = ?", (sid,))[0], 1)
        self.assertEqual(fetch_one("SELECT COUNT(*) FROM attempts WHERE student_id = ?", (sid,))[0],
                         r1["attempts_recorded"])
        self.assertEqual(client.get(f"/students/{sid}").json()["student"]["coins"], coins_before + r1["score"])

    def test_same_game_round_is_saved_once(self):
        _, t, _ = login_teacher("Dup Game Teacher")
        sid = new_student(t, "Dup Game Kid")
        body = {"student_id": sid, "game_id": "english_unit1_adventure", "score": 80, "stars": 2,
                "completed_challenges": 4, "total_challenges": 5, "client_ref": ref()}
        r1 = client.post("/game/save-attempt", json=body)
        r2 = client.post("/game/save-attempt", json=body)
        self.assertEqual((r1.status_code, r2.status_code), (200, 200), r1.text)
        self.assertEqual(r1.json()["game_attempt_id"], r2.json()["game_attempt_id"])
        self.assertEqual(fetch_one("SELECT COUNT(*) FROM game_attempts WHERE student_id = ?", (sid,))[0], 1)

    def test_bad_client_ref_rejected(self):
        r = client.post("/answer", json={"student_id": "x", "question_id": "Q1_C2", "student_answer": "a",
                                         "client_ref": "bad ref with spaces"})
        self.assertEqual(r.status_code, 422)


if __name__ == "__main__":
    unittest.main()
