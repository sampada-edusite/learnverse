"""Shared domain services: students, progress, assignments, quizzes, analytics."""
import json
import secrets
from datetime import datetime, timedelta, timezone

from answer_checker import check_answer
from database import execute_commit, fetch_all, fetch_dict, fetch_dicts, fetch_one, get_connection, now_utc
from mastery_engine import status_for

ASSIGNMENT_KINDS = ("lesson", "quiz", "game")
DEFAULT_LESSON_TARGET = 5


class ServiceError(Exception):
    def __init__(self, message, status=400):
        super().__init__(message)
        self.status = status


# ----------------------------------------------------------------- students

def public_student(row, teachers_by_student=None, teachers_by_id=None):
    """Student fields safe to return. teachers_by_student/teachers_by_id are optional pre-fetched lookups
    (see student_teacher_lookup) so a list of students does not need two queries per student."""
    if not row:
        return None
    if teachers_by_student is None:
        teachers_by_student, teachers_by_id = student_teacher_lookup([row["student_id"]], [row.get("teacher_id")])
    teachers = teachers_by_student.get(row["student_id"], [])
    teacher = teachers_by_id.get(row.get("teacher_id")) if row.get("teacher_id") else None
    if teacher is None and teachers:
        teacher = {k: teachers[0][k] for k in ("teacher_id", "name", "school")}
    return {
        "student_id": row["student_id"],
        "name": row["name"],
        "nickname": row.get("nickname"),
        "student_class": row["student_class"],
        "parent_mobile_masked": mask_mobile(row.get("parent_mobile")),
        "roll_no": row.get("roll_no"),
        "coins": row.get("coins", 0),
        "teacher": teacher,
        "teachers": teachers,
        "created_at": row.get("created_at"),
        "last_active": row.get("last_active"),
    }


def _marks(values):
    return ",".join("?" * len(values))


def student_teacher_lookup(student_ids, teacher_ids=()):
    """({student_id: [teachers in join order]}, {teacher_id: teacher}) in two queries."""
    by_student, by_id = {}, {}
    student_ids = [s for s in dict.fromkeys(student_ids) if s]
    if student_ids:
        for t in fetch_dicts(
                "SELECT ts.student_id, t.teacher_id, t.name, t.school, ts.subject FROM teacher_students ts "
                f"JOIN teachers t ON t.teacher_id = ts.teacher_id WHERE ts.student_id IN ({_marks(student_ids)}) "
                "ORDER BY ts.added_at", student_ids):
            sid = t.pop("student_id")
            by_student.setdefault(sid, []).append(t)
    teacher_ids = [t for t in dict.fromkeys(teacher_ids) if t]
    if teacher_ids:
        for t in fetch_dicts(f"SELECT teacher_id, name, school FROM teachers WHERE teacher_id IN ({_marks(teacher_ids)})",
                             teacher_ids):
            by_id[t["teacher_id"]] = t
    return by_student, by_id


def mask_mobile(mobile):
    if not mobile:
        return None
    return f"{mobile[:2]}******{mobile[-2:]}"


def get_student_row(student_id):
    return fetch_dict("SELECT * FROM students WHERE student_id = ?", (student_id,))


def new_student_id():
    while True:
        sid = "stu_" + secrets.token_hex(5)
        if not fetch_one("SELECT 1 FROM students WHERE student_id = ?", (sid,)):
            return sid


def create_student(name, student_class, parent_mobile, nickname=None, teacher_id=None, roll_no=None):
    sid = new_student_id()
    execute_commit(
        "INSERT INTO students (student_id, name, nickname, student_class, parent_mobile, roll_no, teacher_id, "
        "created_at, last_active) VALUES (?, ?, ?, ?, ?, ?, ?, ?, NULL)",
        (sid, name, nickname, student_class, parent_mobile, roll_no, teacher_id, now_utc()),
    )
    if teacher_id:
        link_student(teacher_id, sid, roll_no)
    return get_student_row(sid)


# ----------------------------------------------------------------- teacher <-> student membership

def teacher_student_ids(teacher_id):
    return [r[0] for r in fetch_all("SELECT student_id FROM teacher_students WHERE teacher_id = ?", (teacher_id,))]


def teacher_students_rows(teacher_id):
    """Students in this teacher's class, with this teacher's own roll number / subject."""
    return fetch_dicts(
        "SELECT s.*, COALESCE(ts.roll_no, s.roll_no) AS roll_no, ts.subject AS class_subject, ts.added_at "
        "FROM teacher_students ts JOIN students s ON s.student_id = ts.student_id WHERE ts.teacher_id = ? "
        "ORDER BY s.student_class, COALESCE(ts.roll_no, s.roll_no), s.name", (teacher_id,))


def is_teacher_student(teacher_id, student_id):
    return bool(fetch_one("SELECT 1 FROM teacher_students WHERE teacher_id = ? AND student_id = ?",
                          (teacher_id, student_id)))


def link_student(teacher_id, student_id, roll_no=None, subject=None):
    """Add an existing student to a teacher's class (no duplicate student account is created)."""
    execute_commit(
        "INSERT INTO teacher_students (teacher_id, student_id, subject, roll_no, added_at) VALUES (?, ?, ?, ?, ?) "
        "ON CONFLICT(teacher_id, student_id) DO UPDATE SET roll_no = COALESCE(excluded.roll_no, teacher_students.roll_no), "
        "subject = COALESCE(excluded.subject, teacher_students.subject)",
        (teacher_id, student_id, subject, roll_no, now_utc()),
    )
    execute_commit("UPDATE students SET teacher_id = ? WHERE student_id = ? AND (teacher_id IS NULL OR teacher_id = '')",
                   (teacher_id, student_id))


def unlink_student(teacher_id, student_id):
    execute_commit("DELETE FROM teacher_students WHERE teacher_id = ? AND student_id = ?", (teacher_id, student_id))
    other = fetch_one("SELECT teacher_id FROM teacher_students WHERE student_id = ? ORDER BY added_at LIMIT 1", (student_id,))
    execute_commit("UPDATE students SET teacher_id = ? WHERE student_id = ? AND teacher_id = ?",
                   (other[0] if other else None, student_id, teacher_id))


def find_student(name, parent_mobile):
    rows = fetch_dicts("SELECT * FROM students WHERE parent_mobile = ?", (parent_mobile,))
    key = " ".join(name.split()).casefold()
    for r in rows:
        if " ".join(r["name"].split()).casefold() == key:
            return r
    return None


# ----------------------------------------------------------------- progress

def lesson_progress(student_id, subject=None, class_level=None):
    query = "SELECT lesson_id, class, subject, chapter_no, lesson_name, lesson_name_local, description FROM lessons WHERE 1=1"
    params = []
    if subject:
        query += " AND subject = ?"
        params.append(subject)
    if class_level:
        query += " AND class = ?"
        params.append(int(class_level))
    query += " ORDER BY sort_order"
    lessons = fetch_dicts(query, params)
    if not lessons:
        return []
    ids = [l["lesson_id"] for l in lessons]
    marks = ",".join("?" * len(ids))
    concept_rows = fetch_dicts(
        f"""
        SELECT c.concept_id, c.lesson_id, c.name,
               (SELECT COUNT(*) FROM questions q WHERE q.concept_id = c.concept_id) AS question_count,
               (SELECT COUNT(*) FROM attempts a JOIN questions q ON q.question_id = a.question_id
                 WHERE a.student_id = ? AND q.concept_id = c.concept_id) AS total,
               (SELECT COALESCE(SUM(a.is_correct), 0) FROM attempts a JOIN questions q ON q.question_id = a.question_id
                 WHERE a.student_id = ? AND q.concept_id = c.concept_id) AS correct
        FROM concepts c WHERE c.lesson_id IN ({marks}) ORDER BY c.sort_order
        """,
        [student_id, student_id] + ids,
    )
    by_lesson = {}
    for c in concept_rows:
        acc = round(c["correct"] / c["total"] * 100, 1) if c["total"] else 0.0
        c["accuracy"] = acc
        c["status"] = status_for(acc, c["total"])
        by_lesson.setdefault(c["lesson_id"], []).append(c)
    out = []
    for l in lessons:
        cs = by_lesson.get(l["lesson_id"], [])
        total = sum(c["total"] for c in cs)
        correct = sum(c["correct"] for c in cs)
        mastered = sum(1 for c in cs if c["status"] == "Mastered")
        out.append({
            **l,
            "concepts": [{"concept_id": c["concept_id"], "name": c["name"], "status": c["status"],
                          "accuracy": c["accuracy"], "attempts": c["total"], "question_count": c["question_count"]}
                         for c in cs],
            "concept_count": len(cs),
            "mastered_concepts": mastered,
            "attempts": total,
            "accuracy": round(correct / total * 100, 1) if total else 0.0,
            "progress": round(mastered / len(cs), 3) if cs else 0.0,
        })
    return out


def subject_breakdown(student_id, lessons_by_subject=None):
    rows = fetch_dicts(
        """
        SELECT l.subject, COUNT(a.attempt_id) AS attempts, COALESCE(SUM(a.is_correct), 0) AS correct
        FROM attempts a JOIN questions q ON q.question_id = a.question_id
        JOIN concepts c ON c.concept_id = q.concept_id JOIN lessons l ON l.lesson_id = c.lesson_id
        WHERE a.student_id = ? GROUP BY l.subject
        """,
        (student_id,),
    )
    stats = {r["subject"]: r for r in rows}
    if lessons_by_subject is None:  # one lesson_progress call for all subjects
        lessons_by_subject = {}
        for l in lesson_progress(student_id):
            lessons_by_subject.setdefault(l["subject"], []).append(l)
    out = []
    for subject in ("English", "Mathematics", "Marathi"):
        r = stats.get(subject, {"attempts": 0, "correct": 0})
        lessons = lessons_by_subject.get(subject, [])
        concepts = sum(l["concept_count"] for l in lessons)
        mastered = sum(l["mastered_concepts"] for l in lessons)
        out.append({
            "subject": subject,
            "attempts": r["attempts"],
            "accuracy": round(r["correct"] / r["attempts"] * 100, 1) if r["attempts"] else 0.0,
            "lessons": len(lessons),
            "concepts": concepts,
            "mastered_concepts": mastered,
            "progress": round(mastered / concepts, 3) if concepts else 0.0,
        })
    return out


def recent_activity_days(student_id, days=7):
    since = (datetime.now(timezone.utc) - timedelta(days=days)).strftime("%Y-%m-%d")
    rows = fetch_all(
        "SELECT DISTINCT substr(attempt_time, 1, 10) FROM attempts WHERE student_id = ? AND attempt_time >= ? "
        "UNION SELECT DISTINCT substr(created_at, 1, 10) FROM game_attempts WHERE student_id = ? AND created_at >= ?",
        (student_id, since, student_id, since),
    )
    return sorted({r[0] for r in rows})


def streak_days(student_id):
    rows = fetch_all(
        "SELECT DISTINCT substr(attempt_time, 1, 10) FROM attempts WHERE student_id = ? "
        "UNION SELECT DISTINCT substr(created_at, 1, 10) FROM game_attempts WHERE student_id = ?",
        (student_id, student_id),
    )
    days = {r[0] for r in rows}
    streak, day = 0, datetime.now(timezone.utc).date()
    if day.isoformat() not in days:
        day -= timedelta(days=1)
    while day.isoformat() in days:
        streak += 1
        day -= timedelta(days=1)
    return streak


# ----------------------------------------------------------------- assignments

def _assignment_rows(a, student_ids):
    """Raw progress/score data for one assignment and many students, in a single query."""
    created, marks = a["created_at"], _marks(student_ids)
    if a["kind"] == "quiz":
        out = {}
        for r in fetch_dicts(
                "SELECT student_id, score, max_score, submitted_at FROM quiz_submissions WHERE quiz_id = ? "
                f"AND submitted_at >= ? AND student_id IN ({marks}) ORDER BY score DESC, submitted_at ASC",
                [int(a["ref_id"]), created] + list(student_ids)):
            out.setdefault(r["student_id"], r)  # best score per student
        return out
    if a["kind"] == "game":
        return {r["student_id"]: r for r in fetch_dicts(
            "SELECT student_id, MAX(stars) AS stars, MAX(score) AS score, MAX(created_at) AS at FROM game_attempts "
            f"WHERE game_id = ? AND COALESCE(level, 1) >= ? AND created_at >= ? AND student_id IN ({marks}) "
            "GROUP BY student_id", [a["ref_id"], a.get("level") or 1, created] + list(student_ids))}
    return {r["student_id"]: r for r in fetch_dicts(
        f"""
        SELECT a.student_id, COUNT(*) AS n, COALESCE(SUM(a.is_correct), 0) AS k, MAX(a.attempt_time) AS at
        FROM attempts a JOIN questions q ON q.question_id = a.question_id JOIN concepts c ON c.concept_id = q.concept_id
        WHERE c.lesson_id = ? AND a.attempt_time >= ? AND COALESCE(a.source, 'practice') != 'quiz'
          AND a.student_id IN ({marks}) GROUP BY a.student_id
        """, [a["ref_id"], created] + list(student_ids))}


def _assignment_state(a, row):
    """(progress, detail, completed_at, score) from a _assignment_rows entry (None when nothing done).
    score is {"earned", "possible", "percent", "label"} or None if not attempted."""
    if a["kind"] == "quiz":
        if not row:
            return 0.0, "Not attempted yet", None, None
        score = None
        if row["max_score"]:
            pct = round(row["score"] / row["max_score"] * 100)
            score = {"earned": row["score"], "possible": row["max_score"], "percent": pct,
                     "label": f"{row['score']}/{row['max_score']} ({pct}%)"}
        return 1.0, f"Scored {row['score']}/{row['max_score']}", row["submitted_at"], score
    if a["kind"] == "game":
        level = a.get("level") or 1
        if not row or row["stars"] is None:
            return 0.0, f"Play level {level}", None, None
        pct = round(row["stars"] / 3 * 100)
        score = {"earned": row["stars"], "possible": 3, "percent": pct,
                 "label": f"{row['stars']}★ · best score {row['score']}"}
        if row["stars"]:
            return 1.0, f"Played level {level}+ — {row['stars']}★", row["at"], score
        return 0.0, f"Play level {level}", None, score
    target = a.get("target_count") or DEFAULT_LESSON_TARGET
    n = row["n"] if row else 0
    score = None
    if n:
        pct = round(row["k"] / n * 100)
        score = {"earned": row["k"], "possible": n, "percent": pct, "label": f"{row['k']}/{n} correct ({pct}%)"}
    return (min(n / target, 1.0), f"{min(n, target)}/{target} questions practised",
            row["at"] if n >= target else None, score)


def assignment_ref_title(kind, ref_id):
    return assignment_ref_titles([{"kind": kind, "ref_id": ref_id}])[(kind, ref_id)]


def assignment_ref_titles(assignments):
    """{(kind, ref_id): display title} for many assignments, with one query per kind."""
    from games_engine import GAMES_BY_ID
    keys = list(dict.fromkeys((a["kind"], a["ref_id"]) for a in assignments))
    lesson_ids = [r for k, r in keys if k == "lesson"]
    quiz_ids = [int(r) for k, r in keys if k == "quiz" and str(r).isdigit()]
    lessons = {r["lesson_id"]: r for r in fetch_dicts(
        f"SELECT lesson_id, lesson_name, subject FROM lessons WHERE lesson_id IN ({_marks(lesson_ids)})",
        lesson_ids)} if lesson_ids else {}
    quizzes = {r["quiz_id"]: r for r in fetch_dicts(
        f"SELECT quiz_id, title, quiz_type FROM quizzes WHERE quiz_id IN ({_marks(quiz_ids)})",
        quiz_ids)} if quiz_ids else {}
    out = {}
    for kind, ref_id in keys:
        if kind == "lesson":
            r = lessons.get(ref_id)
            out[(kind, ref_id)] = f"{r['subject']} · {r['lesson_name']}" if r else ref_id
        elif kind == "quiz":
            r = quizzes.get(int(ref_id)) if str(ref_id).isdigit() else None
            if not r:
                out[(kind, ref_id)] = f"Quiz #{ref_id}"
                continue
            label = {"homework": "Homework", "test": "Test"}.get(r.get("quiz_type"), "Quiz")
            out[(kind, ref_id)] = r["title"] if r["title"].startswith(f"{label} ·") else f"{label} · {r['title']}"
        else:
            g = GAMES_BY_ID.get(ref_id)
            out[(kind, ref_id)] = f"Game · {g['title']}" if g else ref_id
    return out


def assignments_for_students(a, student_ids, ref_title=None):
    """{student_id: assignment status} for one assignment, using one query for all students."""
    student_ids = list(dict.fromkeys(student_ids))
    rows = _assignment_rows(a, student_ids) if student_ids else {}
    if ref_title is None:
        ref_title = assignment_ref_title(a["kind"], a["ref_id"])
    today = datetime.now(timezone.utc).strftime("%Y-%m-%d")
    out = {}
    for sid in student_ids:
        progress, detail, completed_at, score = _assignment_state(a, rows.get(sid))
        if progress >= 1.0:
            status = "completed"
        elif a.get("due_date") and a["due_date"] < today:
            status = "overdue"
        else:
            status = "pending"
        out[sid] = {
            "assignment_id": a["assignment_id"], "title": a["title"], "kind": a["kind"], "ref_id": a["ref_id"],
            "ref_title": ref_title, "level": a.get("level"),
            "target_count": a.get("target_count"), "instructions": a.get("instructions"), "due_date": a.get("due_date"),
            "created_at": a["created_at"], "status": status, "progress": round(progress, 3), "detail": detail,
            "completed_at": completed_at, "score": score,
        }
    return out


def assignment_for_student(a, student_id):
    return assignments_for_students(a, [student_id])[student_id]


def student_assignments(student_id, teacher_id=None):
    """Assignments from all of the student's teachers (or only from one teacher when teacher_id is given)."""
    query = ("SELECT a.*, tc.name AS teacher_name FROM assignments a "
             "JOIN assignment_targets t ON t.assignment_id = a.assignment_id "
             "LEFT JOIN teachers tc ON tc.teacher_id = a.teacher_id WHERE t.student_id = ?")
    params = [student_id]
    if teacher_id:
        query += " AND a.teacher_id = ?"
        params.append(teacher_id)
    rows = fetch_dicts(query + " ORDER BY COALESCE(a.due_date, '9999') ASC, a.created_at DESC", params)
    titles = assignment_ref_titles(rows)
    return [{**assignments_for_students(a, [student_id], titles[(a["kind"], a["ref_id"])])[student_id],
             "teacher_id": a["teacher_id"], "teacher_name": a.get("teacher_name")} for a in rows]


# ----------------------------------------------------------------- quizzes

def quiz_with_questions(quiz_id, include_answers=False):
    quiz = fetch_dict("SELECT * FROM quizzes WHERE quiz_id = ?", (quiz_id,))
    if not quiz:
        return None
    qs = fetch_dicts("SELECT id, position, question, options, correct_answer, points, source_question_id, concept_id "
                     "FROM quiz_questions WHERE quiz_id = ? ORDER BY position", (quiz_id,))
    questions = []
    for q in qs:
        item = {"id": q["id"], "position": q["position"], "question": q["question"],
                "options": json.loads(q["options"]), "points": q["points"], "concept_id": q.get("concept_id")}
        if include_answers:
            item["correct_answer"] = q["correct_answer"]
            item["source_question_id"] = q.get("source_question_id")
        questions.append(item)
    quiz["questions"] = questions
    quiz["max_score"] = sum(q["points"] for q in qs)
    return quiz


def save_quiz(teacher_id, data, quiz_id=None):
    questions = data["questions"]
    if not questions:
        raise ServiceError("Add at least one question.", 422)
    for i, q in enumerate(questions, 1):
        opts = [str(o).strip() for o in q["options"] if str(o).strip()]
        if len(opts) < 2:
            raise ServiceError(f"Question {i} needs at least 2 options.", 422)
        if len(set(opts)) != len(opts):
            raise ServiceError(f"Question {i} has duplicate options.", 422)
        if str(q["correct_answer"]).strip() not in opts:
            raise ServiceError(f"Question {i}: the correct answer must be one of the options.", 422)
        q["options"] = opts
    connection = get_connection()
    try:
        cur = connection.cursor()
        if quiz_id is None:
            cur.execute(
                "INSERT INTO quizzes (teacher_id, title, subject, student_class, time_limit_sec, quiz_type, lesson_id, "
                "created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                (teacher_id, data["title"], data["subject"], data["student_class"], data.get("time_limit_sec"),
                 data.get("quiz_type") or "quiz", data.get("lesson_id"), now_utc()),
            )
            quiz_id = cur.lastrowid
        else:
            cur.execute("UPDATE quizzes SET title = ?, subject = ?, student_class = ?, time_limit_sec = ? "
                        "WHERE quiz_id = ? AND teacher_id = ?",
                        (data["title"], data["subject"], data["student_class"], data.get("time_limit_sec"),
                         quiz_id, teacher_id))
            cur.execute("DELETE FROM quiz_questions WHERE quiz_id = ?", (quiz_id,))
        for pos, q in enumerate(questions, 1):
            cur.execute(
                "INSERT INTO quiz_questions (quiz_id, position, question, options, correct_answer, points, "
                "source_question_id, concept_id) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                (quiz_id, pos, q["question"].strip(), json.dumps(q["options"], ensure_ascii=False),
                 str(q["correct_answer"]).strip(), q.get("points") or 1, q.get("question_id"), q.get("concept_id")),
            )
        connection.commit()
    finally:
        connection.close()
    return quiz_with_questions(quiz_id, include_answers=True)


def grade_quiz(quiz_id, student_id, answers, client_ref=None):
    quiz = quiz_with_questions(quiz_id, include_answers=True)
    if not quiz:
        raise ServiceError("Quiz not found.", 404)
    results, score = [], 0
    for q in quiz["questions"]:
        given = answers.get(str(q["id"])) if isinstance(answers, dict) else None
        correct = bool(given) and check_answer(given, q["correct_answer"], q["options"])
        if correct:
            score += q["points"]
        results.append({"id": q["id"], "question": q["question"], "your_answer": given,
                        "correct_answer": q["correct_answer"], "is_correct": correct, "points": q["points"]})
    # A submission the app sends again (retry, double tap) carries the same client_ref: it is graded the
    # same way but saved, rewarded and counted only once.
    duplicate = bool(client_ref and fetch_one("SELECT 1 FROM quiz_submissions WHERE client_ref = ? AND student_id = ?",
                                              (client_ref, student_id)))
    if not duplicate:
        when = now_utc()
        connection = get_connection()
        try:
            cur = connection.cursor()
            cur.execute(
                "INSERT INTO quiz_submissions (quiz_id, student_id, score, max_score, answers, submitted_at, "
                "correct_count, total_questions, client_ref) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?) ON CONFLICT DO NOTHING",
                (quiz_id, student_id, score, quiz["max_score"], json.dumps(answers, ensure_ascii=False), when,
                 sum(1 for r in results if r["is_correct"]), len(results), client_ref),
            )
            duplicate = cur.rowcount == 0  # a concurrent copy of the same request won the race
            if not duplicate:
                cur.execute("UPDATE students SET last_active = ?, coins = coins + ? WHERE student_id = ?",
                            (when, score, student_id))
            connection.commit()
        finally:
            connection.close()
    performance = _record_quiz_performance(student_id, quiz, results, record=not duplicate)
    return {"quiz_id": quiz_id, "title": quiz["title"], "score": score, "max_score": quiz["max_score"],
            "percentage": round(score / quiz["max_score"] * 100) if quiz["max_score"] else 0, "results": results,
            **performance}


def _record_quiz_performance(student_id, quiz, results, record=True):
    """Accuracy = correct answers / total questions x 100. Answers to questions that come from the
    curriculum question bank are also saved as attempts, so chapter-wise mastery and weak concepts update."""
    from mastery_engine import calculate_mastery
    from weak_concept_detector import get_weak_concepts

    by_id = {q["id"]: q for q in quiz["questions"]}
    total = len(results)
    correct_count = sum(1 for r in results if r["is_correct"])
    when = now_utc()
    bank_ids = {row[0] for row in fetch_all(
        "SELECT question_id FROM questions WHERE question_id IN ({})".format(",".join("?" * len(by_id)) or "''"),
        [q.get("source_question_id") for q in by_id.values()]
    )} if by_id else set()

    rows = []
    for r in results:
        qid = by_id[r["id"]].get("source_question_id")
        if qid in bank_ids:
            rows.append((student_id, qid, r["your_answer"] or "", 1 if r["is_correct"] else 0, when))
    if rows and record:
        connection = get_connection()
        try:
            cur = connection.cursor()
            cur.executemany("INSERT INTO attempts (student_id, question_id, student_answer, is_correct, attempt_time, "
                            "source) VALUES (?, ?, ?, ?, ?, 'quiz')", rows)
            connection.commit()
        finally:
            connection.close()

    per_concept = {}
    for r in results:
        cid = by_id[r["id"]].get("concept_id")
        if not cid:
            continue
        c = per_concept.setdefault(cid, {"correct": 0, "total": 0})
        c["total"] += 1
        c["correct"] += 1 if r["is_correct"] else 0
    names = {row["concept_id"]: row for row in fetch_dicts(
        "SELECT c.concept_id, c.name, c.lesson_id, l.lesson_name FROM concepts c JOIN lessons l ON l.lesson_id = c.lesson_id "
        "WHERE c.concept_id IN ({})".format(",".join("?" * len(per_concept)) or "''"), list(per_concept))} if per_concept else {}
    concept_results = []
    for cid, c in per_concept.items():
        mastery = calculate_mastery(student_id, cid)
        concept_results.append({
            "concept_id": cid, "concept_name": names.get(cid, {}).get("name", cid),
            "correct": c["correct"], "total": c["total"],
            "accuracy": round(c["correct"] / c["total"] * 100) if c["total"] else 0,
            "mastery_status": mastery["status"], "mastery_accuracy": mastery["accuracy"],
        })
    lesson_ids = sorted({n["lesson_id"] for n in names.values()})
    weak = get_weak_concepts(student_id, lesson_ids) if lesson_ids else []
    return {
        "correct_count": correct_count,
        "total_questions": total,
        "accuracy": round(correct_count / total * 100, 1) if total else 0.0,
        "attempts_recorded": len(rows),
        "concept_results": concept_results,
        "weak_concepts": [{"concept_id": w["concept_id"], "concept_name": w["concept_name"], "accuracy": w["accuracy"],
                           "status": w["status"]} for w in weak],
    }


# ----------------------------------------------------------------- analytics

# ----------------------------------------------------------------- resume points & history

RESUME_MAX_BYTES = 16_000


def save_resume(student_id, key, state, label=None):
    payload = json.dumps(state, ensure_ascii=False, separators=(",", ":"))
    if len(payload.encode("utf-8")) > RESUME_MAX_BYTES:
        raise ServiceError("Saved progress is too large.", 413)
    execute_commit(
        "INSERT INTO resume_state (student_id, key, label, state, updated_at) VALUES (?, ?, ?, ?, ?) "
        "ON CONFLICT(student_id, key) DO UPDATE SET label = excluded.label, state = excluded.state, "
        "updated_at = excluded.updated_at",
        (student_id, key, (label or "")[:120] or None, payload, now_utc()),
    )
    return get_resume(student_id, key)


def get_resume(student_id, key):
    row = fetch_dict("SELECT key, label, state, updated_at FROM resume_state WHERE student_id = ? AND key = ?",
                     (student_id, key))
    if not row:
        return None
    row["state"] = json.loads(row["state"])
    return row


def list_resume(student_id, limit=5):
    rows = fetch_dicts("SELECT key, label, state, updated_at FROM resume_state WHERE student_id = ? "
                       "ORDER BY updated_at DESC LIMIT ?", (student_id, limit))
    for r in rows:
        r["state"] = json.loads(r["state"])
    return rows


def clear_resume(student_id, key):
    execute_commit("DELETE FROM resume_state WHERE student_id = ? AND key = ?", (student_id, key))


def student_history(student_id, limit=30):
    """Recent answers, quiz results and game rounds, newest first (read-only)."""
    answers = fetch_dicts(
        """
        SELECT a.attempt_time AS at, a.question_id, q.question, a.student_answer, a.is_correct, a.source,
               c.name AS concept_name, l.lesson_id, l.lesson_name, l.subject
        FROM attempts a JOIN questions q ON q.question_id = a.question_id
        JOIN concepts c ON c.concept_id = q.concept_id JOIN lessons l ON l.lesson_id = c.lesson_id
        WHERE a.student_id = ? ORDER BY a.attempt_time DESC, a.attempt_id DESC LIMIT ?
        """,
        (student_id, limit),
    )
    quizzes = fetch_dicts(
        "SELECT s.submitted_at AS at, s.quiz_id, q.title, q.subject, s.score, s.max_score FROM quiz_submissions s "
        "JOIN quizzes q ON q.quiz_id = s.quiz_id WHERE s.student_id = ? ORDER BY s.submitted_at DESC LIMIT ?",
        (student_id, limit),
    )
    games = fetch_dicts(
        "SELECT created_at AS at, game_id, level, score, stars, completed_challenges, total_challenges "
        "FROM game_attempts WHERE student_id = ? ORDER BY created_at DESC LIMIT ?",
        (student_id, limit),
    )
    for a in answers:
        a["is_correct"] = bool(a["is_correct"])
    return {"answers": answers, "quizzes": quizzes, "games": games}


def accuracy_totals(student_ids, teacher_id=None):
    """{student_id: (correct, total)} over every answered question that counts towards accuracy:
    practice answers (typed or spoken) plus every question of each homework, quiz and test submission.

    Quiz answers that are also copied into `attempts` (source 'quiz', for mastery) and game rounds are not
    counted again here, so each answered question is counted exactly once. With teacher_id, homework,
    quizzes and tests are limited to that teacher's own (the same rule as activity_performance)."""
    student_ids = list(dict.fromkeys(student_ids))
    totals = {sid: [0, 0] for sid in student_ids}
    if not student_ids:
        return {}
    marks = _marks(student_ids)
    for sid, correct, total in fetch_all(
            f"SELECT student_id, COALESCE(SUM(is_correct), 0), COUNT(*) FROM attempts WHERE student_id IN ({marks}) "
            "AND COALESCE(source, 'practice') IN ('practice', 'voice') GROUP BY student_id", student_ids):
        totals[sid][0] += correct or 0
        totals[sid][1] += total or 0
    query = ("SELECT s.student_id, COALESCE(SUM(s.correct_count), 0), COALESCE(SUM(s.total_questions), 0) "
             f"FROM quiz_submissions s JOIN quizzes q ON q.quiz_id = s.quiz_id WHERE s.student_id IN ({marks})")
    params = list(student_ids)
    if teacher_id:
        query += " AND q.teacher_id = ?"
        params.append(teacher_id)
    for sid, correct, total in fetch_all(query + " GROUP BY s.student_id", params):
        totals[sid][0] += correct or 0
        totals[sid][1] += total or 0
    return {sid: (c, t) for sid, (c, t) in totals.items()}


def student_summaries(student_ids, teacher_id=None):
    """{student_id: summary} for many students in a fixed number of queries."""
    student_ids = list(dict.fromkeys(student_ids))
    if not student_ids:
        return {}
    marks = _marks(student_ids)
    totals = accuracy_totals(student_ids, teacher_id)
    last = {r[0]: r[1] for r in fetch_all(
        f"SELECT student_id, MAX(attempt_time) FROM attempts WHERE student_id IN ({marks}) GROUP BY student_id",
        student_ids)}
    games = {r[0]: (r[1], r[2]) for r in fetch_all(
        f"SELECT student_id, COUNT(*), COALESCE(SUM(stars), 0) FROM game_attempts WHERE student_id IN ({marks}) "
        "GROUP BY student_id", student_ids)}
    mastered = {r[0]: r[1] for r in fetch_all(
        f"""
        SELECT student_id, COUNT(*) FROM (
            SELECT a.student_id, q.concept_id, SUM(a.is_correct) * 100.0 / COUNT(*) AS acc FROM attempts a
            JOIN questions q ON q.question_id = a.question_id WHERE a.student_id IN ({marks})
            GROUP BY a.student_id, q.concept_id
        ) WHERE acc >= 80 GROUP BY student_id
        """, student_ids)}
    out = {}
    for sid in student_ids:
        correct, total = totals.get(sid, (0, 0))
        g = games.get(sid, (0, 0))
        out[sid] = {
            "attempts": total,
            "correct": correct,
            "accuracy": _acc(correct, total),
            "last_practice": last.get(sid),
            "games_played": g[0],
            "game_stars": g[1],
            "mastered_concepts": mastered.get(sid, 0),
        }
    return out


def student_summary(student_id, teacher_id=None):
    return student_summaries([student_id], teacher_id)[student_id]


def teacher_analytics(teacher_id):
    students = sorted(teacher_students_rows(teacher_id), key=lambda r: r["name"])
    ids = [s["student_id"] for s in students]
    week_ago = (datetime.now(timezone.utc) - timedelta(days=7)).strftime("%Y-%m-%d %H:%M:%S")
    summaries = student_summaries(ids, teacher_id)
    per_student = []
    for s in students:
        summary = summaries[s["student_id"]]
        per_student.append({"student_id": s["student_id"], "name": s["name"], "student_class": s["student_class"],
                            "roll_no": s.get("roll_no"), "last_active": s.get("last_active"), **summary,
                            "active_this_week": bool(s.get("last_active") and s["last_active"] >= week_ago)})
    result = {
        "total_students": len(students),
        "active_this_week": sum(1 for p in per_student if p["active_this_week"]),
        "total_attempts": sum(p["attempts"] for p in per_student),
        # class accuracy = all correct answers / all answered questions (not an average of percentages)
        "average_accuracy": (_acc(sum(p["correct"] for p in per_student), sum(p["attempts"] for p in per_student))
                             if any(p["attempts"] for p in per_student) else None),
        "games_played": sum(p["games_played"] for p in per_student),
        "students": per_student,
        "subjects": [],
        "struggling_concepts": [],
        "daily_activity": [],
        "quiz_average": None,
    }
    if not ids:
        return result
    marks = ",".join("?" * len(ids))
    subj = fetch_dicts(
        f"""
        SELECT l.subject, COUNT(*) AS attempts, SUM(a.is_correct) AS correct, COUNT(DISTINCT a.student_id) AS learners
        FROM attempts a JOIN questions q ON q.question_id = a.question_id
        JOIN concepts c ON c.concept_id = q.concept_id JOIN lessons l ON l.lesson_id = c.lesson_id
        WHERE a.student_id IN ({marks}) GROUP BY l.subject
        """, ids)
    result["subjects"] = [{"subject": r["subject"], "attempts": r["attempts"], "learners": r["learners"],
                           "accuracy": round(r["correct"] / r["attempts"] * 100, 1)} for r in subj]
    concept_rows = fetch_dicts(
        f"""
        SELECT c.concept_id, c.name, l.subject, l.lesson_name, a.student_id,
               COUNT(*) AS n, SUM(a.is_correct) AS ok
        FROM attempts a JOIN questions q ON q.question_id = a.question_id
        JOIN concepts c ON c.concept_id = q.concept_id JOIN lessons l ON l.lesson_id = c.lesson_id
        WHERE a.student_id IN ({marks}) GROUP BY c.concept_id, a.student_id
        """, ids)
    agg = {}
    for r in concept_rows:
        item = agg.setdefault(r["concept_id"], {"concept_id": r["concept_id"], "concept_name": r["name"],
                                                "subject": r["subject"], "lesson_name": r["lesson_name"],
                                                "attempts": 0, "correct": 0, "struggling_students": 0,
                                                "learners": 0})
        item["attempts"] += r["n"]
        item["correct"] += r["ok"]
        item["learners"] += 1
        if r["ok"] * 100.0 / r["n"] < 50:
            item["struggling_students"] += 1
    concepts = []
    for item in agg.values():
        item["accuracy"] = round(item["correct"] / item["attempts"] * 100, 1)
        concepts.append(item)
    concepts.sort(key=lambda c: (-c["struggling_students"], c["accuracy"]))
    result["struggling_concepts"] = [c for c in concepts if c["accuracy"] < 80][:8]

    since = (datetime.now(timezone.utc) - timedelta(days=13)).strftime("%Y-%m-%d")
    daily = {r[0]: r[1] for r in fetch_all(
        f"SELECT substr(attempt_time, 1, 10) AS d, COUNT(*) FROM attempts WHERE student_id IN ({marks}) "
        f"AND attempt_time >= ? GROUP BY d", ids + [since])}
    games_daily = {r[0]: r[1] for r in fetch_all(
        f"SELECT substr(created_at, 1, 10) AS d, COUNT(*) FROM game_attempts WHERE student_id IN ({marks}) "
        f"AND created_at >= ? GROUP BY d", ids + [since])}
    start = datetime.now(timezone.utc).date() - timedelta(days=13)
    result["daily_activity"] = [
        {"date": (start + timedelta(days=i)).isoformat(),
         "attempts": daily.get((start + timedelta(days=i)).isoformat(), 0),
         "games": games_daily.get((start + timedelta(days=i)).isoformat(), 0)}
        for i in range(14)
    ]
    quiz = fetch_one(
        f"SELECT COALESCE(SUM(s.correct_count), 0), COALESCE(SUM(s.total_questions), 0) FROM quiz_submissions s "
        f"JOIN quizzes q ON q.quiz_id = s.quiz_id WHERE q.teacher_id = ? AND s.student_id IN ({marks})",
        [teacher_id] + ids)
    result["quiz_average"] = _acc(quiz[0], quiz[1]) if quiz and quiz[1] else None
    return result


# ----------------------------------------------------------------- activity-wise accuracy

ACTIVITY_TYPES = ("practice", "homework", "quiz", "test")


def _acc(correct, total):
    return round(correct / total * 100, 1) if total else 0.0


def activity_performance(student_id, teacher_id=None):
    """Separate accuracy for every Homework, Quiz, Test and Practice session, plus an overall view.

    Accuracy = correct answers / total questions x 100. With teacher_id, homework/quizzes/tests are
    limited to that teacher's own (practice belongs to the student and is always included)."""
    query = (
        "SELECT s.submission_id, s.quiz_id, s.score, s.max_score, s.answers, s.submitted_at, s.correct_count, "
        "s.total_questions, q.title, q.subject, q.quiz_type, q.teacher_id, t.name AS teacher_name "
        "FROM quiz_submissions s JOIN quizzes q ON q.quiz_id = s.quiz_id LEFT JOIN teachers t ON t.teacher_id = q.teacher_id "
        "WHERE s.student_id = ?")
    params = [student_id]
    if teacher_id:
        query += " AND q.teacher_id = ?"
        params.append(teacher_id)
    subs = fetch_dicts(query + " ORDER BY s.submitted_at DESC", params)

    activities, quiz_cache = [], {}
    for s in subs:
        correct, total = s.get("correct_count"), s.get("total_questions")
        if correct is None or total is None:  # submissions saved before counts were stored: re-grade answers
            quiz = quiz_cache.get(s["quiz_id"]) or quiz_with_questions(s["quiz_id"], include_answers=True)
            quiz_cache[s["quiz_id"]] = quiz
            given = json.loads(s["answers"] or "{}")
            qs = quiz["questions"] if quiz else []
            total = len(qs)
            correct = sum(1 for q in qs if given.get(str(q["id"])) and
                          check_answer(given.get(str(q["id"])), q["correct_answer"], q["options"]))
        kind = s.get("quiz_type") if s.get("quiz_type") in ("homework", "quiz", "test") else "quiz"
        activities.append({
            "activity_id": f"{kind}-{s['submission_id']}", "type": kind, "title": s["title"], "subject": s["subject"],
            "date": s["submitted_at"], "teacher_name": s.get("teacher_name"), "quiz_id": s["quiz_id"],
            "correct": correct, "incorrect": total - correct, "total": total,
            "marks": {"earned": s["score"], "possible": s["max_score"]}, "accuracy": _acc(correct, total),
        })

    sessions = fetch_dicts(
        """
        SELECT c.lesson_id, l.lesson_name, l.subject, substr(a.attempt_time, 1, 10) AS day,
               COUNT(*) AS total, COALESCE(SUM(a.is_correct), 0) AS correct, MAX(a.attempt_time) AS last_at
        FROM attempts a JOIN questions q ON q.question_id = a.question_id
        JOIN concepts c ON c.concept_id = q.concept_id JOIN lessons l ON l.lesson_id = c.lesson_id
        WHERE a.student_id = ? AND COALESCE(a.source, 'practice') IN ('practice', 'voice')
        GROUP BY c.lesson_id, day ORDER BY last_at DESC
        """, (student_id,))
    for p in sessions:
        activities.append({
            "activity_id": f"practice-{p['lesson_id']}-{p['day']}", "type": "practice",
            "title": f"Practice · {p['lesson_name']}", "subject": p["subject"], "date": p["last_at"],
            "teacher_name": None, "correct": p["correct"], "incorrect": p["total"] - p["correct"], "total": p["total"],
            "marks": {"earned": p["correct"], "possible": p["total"]}, "accuracy": _acc(p["correct"], p["total"]),
        })
    activities.sort(key=lambda a: a["date"] or "", reverse=True)

    def summary(items):
        c = sum(a["correct"] for a in items)
        t = sum(a["total"] for a in items)
        return {"activities": len(items), "correct": c, "incorrect": t - c, "total": t,
                "marks": {"earned": sum(a["marks"]["earned"] or 0 for a in items),
                          "possible": sum(a["marks"]["possible"] or 0 for a in items)},
                "accuracy": _acc(c, t)}

    return {
        "student_id": student_id,
        "overall": summary(activities),
        "by_type": {t: summary([a for a in activities if a["type"] == t]) for t in ACTIVITY_TYPES},
        "activities": activities,
    }
