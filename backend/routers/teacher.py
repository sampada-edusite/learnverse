"""Teacher dashboard API: students, assignments, quizzes and analytics (authenticated)."""
import random
from typing import List, Literal, Optional, Union

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field, field_validator

import auth
import games_engine
import services
from database import execute_commit, fetch_all, fetch_dict, fetch_dicts, get_connection, now_utc
from routers.auth_routes import current_teacher, teacher_public
from routers.students import parse_class

router = APIRouter(prefix="/teacher", tags=["teacher"])


class StudentIn(BaseModel):
    name: str = Field(..., min_length=2, max_length=40)
    student_class: Union[int, str] = 1
    parent_mobile: str
    nickname: Optional[str] = Field(None, max_length=20)
    roll_no: Optional[str] = Field(None, max_length=10)

    @field_validator("student_class")
    @classmethod
    def _cls(cls, v):
        return parse_class(v)


class AssignmentIn(BaseModel):
    title: str = Field(..., min_length=2, max_length=100)
    kind: Literal["lesson", "quiz", "game"]
    ref_id: str
    level: Optional[int] = Field(None, ge=1, le=games_engine.LEVELS)
    target_count: Optional[int] = Field(None, ge=1, le=50)
    instructions: Optional[str] = Field(None, max_length=500)
    due_date: Optional[str] = Field(None, pattern=r"^\d{4}-\d{2}-\d{2}$")
    student_ids: List[str] = []


class QuizQuestionIn(BaseModel):
    question: str = Field(..., min_length=2, max_length=300)
    options: List[str] = Field(..., min_length=2, max_length=6)
    correct_answer: str
    points: int = Field(1, ge=1, le=10)
    question_id: Optional[str] = Field(None, max_length=40)   # source question in the curriculum bank
    concept_id: Optional[str] = Field(None, max_length=40)    # topic, for chapter-wise mastery


class QuizIn(BaseModel):
    title: str = Field(..., min_length=2, max_length=100)
    subject: Literal["English", "Mathematics", "Marathi"]
    student_class: int = Field(1, ge=1, le=10)
    time_limit_sec: Optional[int] = Field(None, ge=30, le=3600)
    questions: List[QuizQuestionIn] = Field(..., min_length=1, max_length=50)


class QuizGenerate(BaseModel):
    lesson_id: str
    count: int = Field(5, ge=1, le=20)


def _err(exc):
    return HTTPException(status_code=exc.status, detail=str(exc))


def own_student(teacher, student_id):
    if not services.is_teacher_student(teacher["teacher_id"], student_id):
        raise HTTPException(status_code=404, detail="Student not found in your class.")
    row = services.get_student_row(student_id)
    link = fetch_dict("SELECT roll_no FROM teacher_students WHERE teacher_id = ? AND student_id = ?",
                      (teacher["teacher_id"], student_id))
    if link and link.get("roll_no"):
        row["roll_no"] = link["roll_no"]
    return row


# ----------------------------------------------------------------- overview & catalog

@router.get("/overview")
def overview(teacher=Depends(current_teacher)):
    return {"teacher": teacher_public(teacher), "analytics": services.teacher_analytics(teacher["teacher_id"])}


@router.get("/catalog")
def catalog(teacher=Depends(current_teacher)):
    lessons = fetch_dicts("SELECT lesson_id, class, subject, chapter_no, lesson_name, lesson_name_local "
                          "FROM lessons ORDER BY sort_order")
    quizzes = fetch_dicts("SELECT quiz_id, title, subject, student_class FROM quizzes WHERE teacher_id = ? "
                          "ORDER BY created_at DESC", (teacher["teacher_id"],))
    return {"lessons": lessons, "games": games_engine.catalog(), "quizzes": quizzes,
            "levels": games_engine.LEVELS}


# ----------------------------------------------------------------- students

@router.get("/students")
def list_students(teacher=Depends(current_teacher)):
    rows = services.teacher_students_rows(teacher["teacher_id"])
    ids = [r["student_id"] for r in rows]
    by_student, by_id = services.student_teacher_lookup(ids, [r.get("teacher_id") for r in rows])
    summaries = services.student_summaries(ids, teacher["teacher_id"])
    out = []
    for r in rows:
        item = services.public_student(r, by_student, by_id)
        item["parent_mobile"] = r["parent_mobile"]
        item["roll_no"] = r.get("roll_no")
        item["summary"] = summaries[r["student_id"]]
        out.append(item)
    return {"students": out, "class_code": teacher["class_code"]}


@router.post("/students")
def add_student(body: StudentIn, teacher=Depends(current_teacher)):
    try:
        name = auth.clean_name(body.name)
        mobile = auth.normalize_mobile(body.parent_mobile)
    except auth.AuthError as exc:
        raise _err(exc)
    roll_no = (body.roll_no or "").strip() or None
    existing = services.find_student(name, mobile)
    if existing:
        # The same child may learn with several teachers: link the existing account (no duplicate).
        services.link_student(teacher["teacher_id"], existing["student_id"], roll_no)
        row = services.get_student_row(existing["student_id"])
    else:
        row = services.create_student(name, body.student_class, mobile, (body.nickname or "").strip() or None,
                                      teacher["teacher_id"], roll_no)
    item = services.public_student(row)
    item["parent_mobile"] = row["parent_mobile"]
    item["roll_no"] = roll_no or item.get("roll_no")
    return {"student": item, "existing": bool(existing)}


@router.put("/students/{student_id}")
def update_student(student_id: str, body: StudentIn, teacher=Depends(current_teacher)):
    own_student(teacher, student_id)
    try:
        name = auth.clean_name(body.name)
        mobile = auth.normalize_mobile(body.parent_mobile)
    except auth.AuthError as exc:
        raise _err(exc)
    roll_no = (body.roll_no or "").strip() or None
    execute_commit(
        "UPDATE students SET name = ?, student_class = ?, parent_mobile = ?, nickname = ? WHERE student_id = ?",
        (name, body.student_class, mobile, (body.nickname or "").strip() or None, student_id),
    )
    # Roll number belongs to this teacher's class only.
    execute_commit("UPDATE teacher_students SET roll_no = ? WHERE teacher_id = ? AND student_id = ?",
                   (roll_no, teacher["teacher_id"], student_id))
    row = services.get_student_row(student_id)
    item = services.public_student(row)
    item["parent_mobile"] = row["parent_mobile"]
    item["roll_no"] = roll_no
    return {"student": item}


@router.delete("/students/{student_id}")
def remove_student(student_id: str, teacher=Depends(current_teacher)):
    """Removes the student from this class. The child's own learning history is kept."""
    own_student(teacher, student_id)
    connection = get_connection()
    try:
        cur = connection.cursor()
        cur.execute("DELETE FROM assignment_targets WHERE student_id = ? AND assignment_id IN "
                    "(SELECT assignment_id FROM assignments WHERE teacher_id = ?)", (student_id, teacher["teacher_id"]))
        connection.commit()
    finally:
        connection.close()
    services.unlink_student(teacher["teacher_id"], student_id)  # other teachers' classes are untouched
    return {"removed": True}


@router.get("/students/{student_id}/progress")
def student_progress(student_id: str, teacher=Depends(current_teacher)):
    row = own_student(teacher, student_id)
    from weak_concept_detector import get_weak_concepts
    from game_progress import get_game_attempts
    lessons = {s: [] for s in ("English", "Mathematics", "Marathi")}
    for lesson in services.lesson_progress(student_id):
        if lesson["subject"] in lessons:
            lessons[lesson["subject"]].append(lesson)
    quiz_results = fetch_dicts(
        "SELECT s.quiz_id, q.title, s.score, s.max_score, s.submitted_at FROM quiz_submissions s "
        "JOIN quizzes q ON q.quiz_id = s.quiz_id WHERE s.student_id = ? AND q.teacher_id = ? "
        "ORDER BY s.submitted_at DESC LIMIT 20", (student_id, teacher["teacher_id"]))
    recent = fetch_dicts(
        "SELECT a.question_id, q.question, a.student_answer, a.is_correct, a.attempt_time, c.name AS concept_name "
        "FROM attempts a JOIN questions q ON q.question_id = a.question_id "
        "JOIN concepts c ON c.concept_id = q.concept_id WHERE a.student_id = ? "
        "ORDER BY a.attempt_time DESC, a.attempt_id DESC LIMIT 15", (student_id,))
    student = services.public_student(row)
    student["parent_mobile"] = row["parent_mobile"]
    return {
        "student": student,
        "summary": services.student_summary(student_id, teacher["teacher_id"]),
        "streak_days": services.streak_days(student_id),
        "subjects": services.subject_breakdown(student_id, lessons),
        "lessons": lessons,
        "weak_concepts": get_weak_concepts(student_id)[:10],
        "games": [g for g in games_engine.catalog(student_id) if g["total_stars"] > 0],
        "recent_games": get_game_attempts(student_id, limit=10),
        "quiz_results": quiz_results,
        "recent_attempts": recent,
        "assignments": services.student_assignments(student_id, teacher["teacher_id"]),
        "badges": games_engine.student_badges(student_id),
    }


@router.get("/students/{student_id}/performance")
def student_performance(student_id: str, teacher=Depends(current_teacher)):
    """Activity-wise and overall accuracy of a student in this teacher's class (this teacher's homework,
    quizzes and tests, plus the student's practice sessions)."""
    own_student(teacher, student_id)
    return services.activity_performance(student_id, teacher["teacher_id"])


# ----------------------------------------------------------------- assignments

def _validate_ref(teacher, kind, ref_id):
    if kind == "lesson" and not fetch_dict("SELECT 1 AS x FROM lessons WHERE lesson_id = ?", (ref_id,)):
        raise HTTPException(status_code=422, detail="Unknown lesson.")
    if kind == "quiz":
        if not ref_id.isdigit() or not fetch_dict("SELECT 1 AS x FROM quizzes WHERE quiz_id = ? AND teacher_id = ?",
                                                  (int(ref_id), teacher["teacher_id"])):
            raise HTTPException(status_code=422, detail="Unknown quiz.")
    if kind == "game" and ref_id not in games_engine.GAMES_BY_ID:
        raise HTTPException(status_code=422, detail="Unknown game.")


@router.get("/assignments")
def list_assignments(teacher=Depends(current_teacher)):
    rows = fetch_dicts("SELECT * FROM assignments WHERE teacher_id = ? ORDER BY created_at DESC",
                       (teacher["teacher_id"],))
    targets_by = {}
    if rows:
        ids = [a["assignment_id"] for a in rows]
        for aid, sid in fetch_all("SELECT assignment_id, student_id FROM assignment_targets WHERE assignment_id IN "
                                  f"({','.join('?' * len(ids))})", ids):
            targets_by.setdefault(aid, []).append(sid)
    titles = services.assignment_ref_titles(rows)
    out = []
    for a in rows:
        targets = targets_by.get(a["assignment_id"], [])
        title = titles[(a["kind"], a["ref_id"])]
        per_student = list(services.assignments_for_students(a, targets, title).values())
        statuses = [s["status"] for s in per_student]
        scored = [s["score"] for s in per_student if s.get("score")]
        # Quiz and lesson scores are pooled (total earned / total possible); a game's score is its stars.
        possible = sum(sc["possible"] for sc in scored)
        out.append({**a, "ref_title": title,
                    "assigned": len(targets), "completed": statuses.count("completed"),
                    "overdue": statuses.count("overdue"), "pending": statuses.count("pending"),
                    "average_score": round(sum(sc["earned"] for sc in scored) / possible * 100) if possible else None,
                    "scored": len(scored)})
    return {"assignments": out}


@router.post("/assignments")
def create_assignment(body: AssignmentIn, teacher=Depends(current_teacher)):
    return _insert_assignment(teacher, body)


def _insert_assignment(teacher, body: AssignmentIn):
    _validate_ref(teacher, body.kind, body.ref_id)
    my_students = set(services.teacher_student_ids(teacher["teacher_id"]))
    targets = set(body.student_ids) if body.student_ids else my_students
    if not targets:
        raise HTTPException(status_code=422, detail="Add students to your class before creating assignments.")
    if not targets <= my_students:
        raise HTTPException(status_code=422, detail="Some selected students are not in your class.")
    connection = get_connection()
    try:
        cur = connection.cursor()
        cur.execute(
            "INSERT INTO assignments (teacher_id, title, kind, ref_id, level, target_count, instructions, due_date, "
            "created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (teacher["teacher_id"], body.title.strip(), body.kind, body.ref_id,
             body.level if body.kind == "game" else None,
             (body.target_count or services.DEFAULT_LESSON_TARGET) if body.kind == "lesson" else None,
             (body.instructions or "").strip() or None, body.due_date, now_utc()),
        )
        aid = cur.lastrowid
        cur.executemany("INSERT INTO assignment_targets (assignment_id, student_id) VALUES (?, ?)",
                        [(aid, sid) for sid in sorted(targets)])
        connection.commit()
    finally:
        connection.close()
    return {"assignment": fetch_dict("SELECT * FROM assignments WHERE assignment_id = ?", (aid,)),
            "assigned": len(targets)}


@router.get("/assignments/{assignment_id}")
def assignment_detail(assignment_id: int, teacher=Depends(current_teacher)):
    a = fetch_dict("SELECT * FROM assignments WHERE assignment_id = ? AND teacher_id = ?",
                   (assignment_id, teacher["teacher_id"]))
    if not a:
        raise HTTPException(status_code=404, detail="Assignment not found.")
    rows = fetch_dicts("SELECT s.student_id, s.name, s.roll_no FROM assignment_targets t "
                       "JOIN students s ON s.student_id = t.student_id WHERE t.assignment_id = ? ORDER BY s.name",
                       (assignment_id,))
    title = services.assignment_ref_title(a["kind"], a["ref_id"])
    states = services.assignments_for_students(a, [r["student_id"] for r in rows], title)
    students = [{**r, **{k: v for k, v in states[r["student_id"]].items()
                         if k in ("status", "progress", "detail", "completed_at")}} for r in rows]
    return {"assignment": {**a, "ref_title": title},
            "students": students}


@router.delete("/assignments/{assignment_id}")
def delete_assignment(assignment_id: int, teacher=Depends(current_teacher)):
    a = fetch_dict("SELECT 1 AS x FROM assignments WHERE assignment_id = ? AND teacher_id = ?",
                   (assignment_id, teacher["teacher_id"]))
    if not a:
        raise HTTPException(status_code=404, detail="Assignment not found.")
    execute_commit("DELETE FROM assignment_targets WHERE assignment_id = ?", (assignment_id,))
    execute_commit("DELETE FROM assignments WHERE assignment_id = ?", (assignment_id,))
    return {"deleted": True}


# ----------------------------------------------------------------- quizzes

@router.get("/quizzes")
def list_quizzes(teacher=Depends(current_teacher)):
    rows = fetch_dicts(
        "SELECT q.*, (SELECT COUNT(*) FROM quiz_questions qq WHERE qq.quiz_id = q.quiz_id) AS question_count, "
        "(SELECT COUNT(*) FROM quiz_submissions s WHERE s.quiz_id = q.quiz_id) AS submissions, "
        "(SELECT SUM(correct_count) * 100.0 / SUM(total_questions) FROM quiz_submissions s "
        " WHERE s.quiz_id = q.quiz_id AND total_questions > 0) AS average FROM quizzes q WHERE teacher_id = ? ORDER BY created_at DESC",
        (teacher["teacher_id"],))
    for r in rows:
        r["average"] = round(r["average"], 1) if r["average"] is not None else None
    return {"quizzes": rows}


@router.post("/quizzes")
def create_quiz(body: QuizIn, teacher=Depends(current_teacher)):
    try:
        return {"quiz": services.save_quiz(teacher["teacher_id"], body.model_dump())}
    except services.ServiceError as exc:
        raise _err(exc)


@router.get("/quizzes/{quiz_id}")
def get_quiz(quiz_id: int, teacher=Depends(current_teacher)):
    quiz = services.quiz_with_questions(quiz_id, include_answers=True)
    if not quiz or quiz["teacher_id"] != teacher["teacher_id"]:
        raise HTTPException(status_code=404, detail="Quiz not found.")
    quiz["submissions"] = fetch_dicts(
        "SELECT s.submission_id, s.student_id, st.name, s.score, s.max_score, s.submitted_at FROM quiz_submissions s "
        "LEFT JOIN students st ON st.student_id = s.student_id WHERE s.quiz_id = ? ORDER BY s.submitted_at DESC",
        (quiz_id,))
    return {"quiz": quiz}


@router.put("/quizzes/{quiz_id}")
def update_quiz(quiz_id: int, body: QuizIn, teacher=Depends(current_teacher)):
    quiz = fetch_dict("SELECT teacher_id FROM quizzes WHERE quiz_id = ?", (quiz_id,))
    if not quiz or quiz["teacher_id"] != teacher["teacher_id"]:
        raise HTTPException(status_code=404, detail="Quiz not found.")
    try:
        return {"quiz": services.save_quiz(teacher["teacher_id"], body.model_dump(), quiz_id=quiz_id)}
    except services.ServiceError as exc:
        raise _err(exc)


@router.delete("/quizzes/{quiz_id}")
def delete_quiz(quiz_id: int, teacher=Depends(current_teacher)):
    quiz = fetch_dict("SELECT teacher_id FROM quizzes WHERE quiz_id = ?", (quiz_id,))
    if not quiz or quiz["teacher_id"] != teacher["teacher_id"]:
        raise HTTPException(status_code=404, detail="Quiz not found.")
    linked = fetch_dict("SELECT COUNT(*) AS n FROM assignments WHERE kind = 'quiz' AND ref_id = ?", (str(quiz_id),))
    if linked and linked["n"]:
        raise HTTPException(status_code=409, detail="Delete the assignments that use this quiz first.")
    execute_commit("DELETE FROM quiz_questions WHERE quiz_id = ?", (quiz_id,))
    execute_commit("DELETE FROM quizzes WHERE quiz_id = ?", (quiz_id,))
    return {"deleted": True}


@router.post("/quizzes/generate")
def generate_quiz_questions(body: QuizGenerate, teacher=Depends(current_teacher)):
    """Draft syllabus questions (with options and answers) from a chapter for the teacher to review."""
    import homework_ai
    lesson = fetch_dict("SELECT lesson_id, lesson_name, subject, class FROM lessons WHERE lesson_id = ?",
                        (body.lesson_id,))
    if not lesson:
        raise HTTPException(status_code=404, detail="Lesson not found.")
    return {"lesson": lesson, "questions": homework_ai.bank_quiz_questions(teacher["teacher_id"], body.lesson_id, body.count)}


# ----------------------------------------------------------------- AI homework (chapter-wise)

class HomeworkGenerate(BaseModel):
    lesson_id: str
    count: int = Field(8, ge=3, le=15)
    concept_ids: List[str] = []                    # topics; empty = whole chapter
    kind: Literal["homework", "quiz", "test"] = "homework"


class HomeworkAssign(BaseModel):
    lesson_id: str
    kind: Literal["homework", "quiz", "test"] = "homework"
    title: str = Field(..., min_length=2, max_length=100)
    instructions: Optional[str] = Field(None, max_length=500)
    due_date: Optional[str] = Field(None, pattern=r"^\d{4}-\d{2}-\d{2}$")
    time_limit_sec: Optional[int] = Field(None, ge=30, le=3600)
    questions: List[QuizQuestionIn] = Field(..., min_length=1, max_length=20)
    student_ids: List[str] = []
    add_practice: bool = False
    practice_target: int = Field(5, ge=1, le=30)
    practice_student_ids: List[str] = []


@router.get("/homework/engine")
def homework_engine(teacher=Depends(current_teacher)):
    import homework_ai
    return {"engine": "claude" if homework_ai.claude_configured() else "ml-bank",
            "model": homework_ai.CLAUDE_MODEL if homework_ai.claude_configured() else None}


@router.post("/homework/generate")
def homework_generate(body: HomeworkGenerate, teacher=Depends(current_teacher)):
    """Draft chapter homework for the teacher to review (nothing is saved or assigned yet)."""
    import homework_ai
    try:
        return homework_ai.generate_homework(teacher["teacher_id"], body.lesson_id, body.count,
                                             concept_ids=body.concept_ids, kind=body.kind)
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc))


@router.post("/homework/assign")
def homework_assign(body: HomeworkAssign, teacher=Depends(current_teacher)):
    """Save the reviewed homework as a quiz, assign it, and optionally assign extra chapter practice."""
    lesson = fetch_dict("SELECT lesson_id, subject, class FROM lessons WHERE lesson_id = ?", (body.lesson_id,))
    if not lesson:
        raise HTTPException(status_code=404, detail="Lesson not found.")
    try:
        quiz = services.save_quiz(teacher["teacher_id"], {
            "title": body.title.strip(), "subject": lesson["subject"], "student_class": lesson["class"],
            "time_limit_sec": body.time_limit_sec if body.kind in ("quiz", "test") else None, "quiz_type": body.kind,
            "lesson_id": body.lesson_id, "questions": [q.model_dump() for q in body.questions]})
    except services.ServiceError as exc:
        raise HTTPException(status_code=exc.status, detail=str(exc))
    homework = _insert_assignment(teacher, AssignmentIn(
        title=body.title, kind="quiz", ref_id=str(quiz["quiz_id"]), instructions=body.instructions,
        due_date=body.due_date, student_ids=body.student_ids))
    practice = None
    if body.add_practice:
        practice = _insert_assignment(teacher, AssignmentIn(
            title=f"Practice · {body.title}"[:100], kind="lesson", ref_id=body.lesson_id,
            target_count=body.practice_target, due_date=body.due_date,
            instructions="Extra practice on the skills that need attention.",
            student_ids=body.practice_student_ids or body.student_ids))
    return {"quiz": quiz, "homework": homework, "practice": practice}
