"""SQLite data layer for LearnVerse.

Storage:
* Default: a local SQLite file next to this module (override with LEARNVERSE_DB).
* Permanent hosted storage: when TURSO_DATABASE_URL and TURSO_AUTH_TOKEN are set (e.g. on Vercel),
  the same SQL runs on a Turso/libSQL database over HTTP, so every server instance shares one
  database and assignments, results, logins and progress are kept permanently.
Importing this module guarantees the schema exists and curriculum content
is seeded, so every engine and test can rely on the tables being present.
"""
import json
import os
import sqlite3
import threading
from datetime import datetime, timezone

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
ON_SERVERLESS = bool(os.environ.get("VERCEL"))
# On Vercel the deployment folder is read-only and every instance has its own short-lived /tmp, so a
# SQLite file there is only a scratch copy (see storage_info / writes_blocked_reason).
_DEFAULT_DB = "/tmp/learnverse.db" if ON_SERVERLESS else os.path.join(BASE_DIR, "learnverse.db")
DB_NAME = os.environ.get("LEARNVERSE_DB", _DEFAULT_DB)
REMOTE_DB_URL = (os.environ.get("TURSO_DATABASE_URL") or os.environ.get("LIBSQL_URL") or "").strip()
REMOTE_DB_TOKEN = (os.environ.get("TURSO_AUTH_TOKEN") or os.environ.get("LIBSQL_AUTH_TOKEN") or "").strip()
USE_REMOTE_DB = bool(REMOTE_DB_URL and REMOTE_DB_TOKEN)


def storage_info():
    """Which storage is active (never includes credentials)."""
    if USE_REMOTE_DB:
        host = REMOTE_DB_URL.split("://", 1)[-1].split("/", 1)[0]
        return {"backend": "turso", "persistent": True, "host": host}
    persistent = not DB_NAME.startswith(("/tmp", "\\tmp")) and not ON_SERVERLESS
    info = {"backend": "sqlite", "persistent": persistent, "path": os.path.basename(DB_NAME)}
    if not persistent:
        # Serverless instances each get their own temporary copy of this file: accounts and progress
        # saved on one instance are missing on the others and are lost when an instance restarts.
        info["warning"] = ("Temporary storage: set TURSO_DATABASE_URL and TURSO_AUTH_TOKEN so every server "
                           "instance shares one permanent database.")
        info["writes_blocked"] = writes_blocked_reason() is not None
    return info


def writes_blocked_reason():
    """Why saving must be refused, or None.

    On a serverless host without the shared database, an account or result saved now would be missing
    on the next request served by another instance and gone after a restart: "Account does not exist"
    after registering, "Your session has expired" right after logging in, vanished homework and scores.
    Refusing the write is honest; pretending it worked is not. LEARNVERSE_ALLOW_TEMP_STORAGE=1 lifts
    this for throw-away preview deployments.
    """
    if USE_REMOTE_DB or not ON_SERVERLESS or os.environ.get("LEARNVERSE_ALLOW_TEMP_STORAGE") == "1":
        return None
    return ("The server's permanent database is not configured (TURSO_DATABASE_URL / TURSO_AUTH_TOKEN), "
            "so nothing can be saved safely right now. Please contact the school administrator.")

SCHEMA = """
CREATE TABLE IF NOT EXISTS meta (
    key TEXT PRIMARY KEY,
    value TEXT
);

CREATE TABLE IF NOT EXISTS lessons (
    lesson_id TEXT PRIMARY KEY,
    class INTEGER NOT NULL DEFAULT 1,
    subject TEXT NOT NULL DEFAULT 'English',
    unit TEXT,
    chapter_no INTEGER,
    lesson_name TEXT NOT NULL,
    lesson_name_local TEXT,
    description TEXT,
    working_video_url TEXT,
    working_video_title TEXT,
    sort_order INTEGER DEFAULT 0
);

CREATE TABLE IF NOT EXISTS concepts (
    concept_id TEXT PRIMARY KEY,
    lesson_id TEXT NOT NULL,
    name TEXT NOT NULL,
    objective TEXT,
    prerequisite TEXT,
    difficulty TEXT DEFAULT 'Easy',
    sort_order INTEGER DEFAULT 0
);

CREATE TABLE IF NOT EXISTS questions (
    question_id TEXT PRIMARY KEY,
    concept_id TEXT NOT NULL,
    question TEXT NOT NULL,
    question_type TEXT NOT NULL DEFAULT 'Short Answer',
    expected_answer TEXT NOT NULL,
    hint TEXT,
    difficulty TEXT DEFAULT 'Easy',
    options TEXT,
    visual TEXT,
    solving_video_url TEXT,
    solving_video_title TEXT,
    sort_order INTEGER DEFAULT 0
);

CREATE TABLE IF NOT EXISTS attempts (
    attempt_id INTEGER PRIMARY KEY AUTOINCREMENT,
    student_id TEXT NOT NULL,
    question_id TEXT NOT NULL,
    student_answer TEXT,
    is_correct INTEGER NOT NULL DEFAULT 0,
    attempt_time TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    source TEXT DEFAULT 'practice'
);
CREATE INDEX IF NOT EXISTS idx_attempts_student ON attempts(student_id);
CREATE INDEX IF NOT EXISTS idx_attempts_question ON attempts(question_id);

CREATE TABLE IF NOT EXISTS game_attempts (
    game_attempt_id INTEGER PRIMARY KEY AUTOINCREMENT,
    student_id TEXT NOT NULL,
    game_id TEXT NOT NULL,
    lesson_id TEXT,
    level INTEGER DEFAULT 1,
    score INTEGER NOT NULL,
    stars INTEGER NOT NULL,
    completed_challenges INTEGER NOT NULL,
    total_challenges INTEGER NOT NULL,
    is_completed INTEGER NOT NULL DEFAULT 1,
    details TEXT,
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);
CREATE INDEX IF NOT EXISTS idx_game_attempts_student ON game_attempts(student_id);

CREATE TABLE IF NOT EXISTS teachers (
    teacher_id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    mobile TEXT NOT NULL UNIQUE,
    school TEXT,
    class_code TEXT UNIQUE,
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    last_login TIMESTAMP
);

CREATE TABLE IF NOT EXISTS students (
    student_id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    nickname TEXT,
    student_class INTEGER NOT NULL DEFAULT 1,
    parent_mobile TEXT,
    roll_no TEXT,
    teacher_id TEXT,
    coins INTEGER NOT NULL DEFAULT 0,
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    last_active TIMESTAMP
);
CREATE INDEX IF NOT EXISTS idx_students_teacher ON students(teacher_id);

CREATE TABLE IF NOT EXISTS otp_requests (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    mobile TEXT NOT NULL,
    purpose TEXT NOT NULL,
    code_hash TEXT NOT NULL,
    payload TEXT,
    attempts INTEGER NOT NULL DEFAULT 0,
    consumed INTEGER NOT NULL DEFAULT 0,
    expires_at TIMESTAMP NOT NULL,
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE IF NOT EXISTS auth_tokens (
    token_hash TEXT PRIMARY KEY,
    user_type TEXT NOT NULL,
    user_id TEXT NOT NULL,
    expires_at TIMESTAMP NOT NULL,
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE IF NOT EXISTS assignments (
    assignment_id INTEGER PRIMARY KEY AUTOINCREMENT,
    teacher_id TEXT NOT NULL,
    title TEXT NOT NULL,
    kind TEXT NOT NULL,
    ref_id TEXT NOT NULL,
    level INTEGER,
    target_count INTEGER,
    instructions TEXT,
    due_date TEXT,
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE IF NOT EXISTS assignment_targets (
    assignment_id INTEGER NOT NULL,
    student_id TEXT NOT NULL,
    PRIMARY KEY (assignment_id, student_id)
);

CREATE TABLE IF NOT EXISTS quizzes (
    quiz_id INTEGER PRIMARY KEY AUTOINCREMENT,
    teacher_id TEXT NOT NULL,
    title TEXT NOT NULL,
    subject TEXT NOT NULL,
    student_class INTEGER NOT NULL DEFAULT 1,
    time_limit_sec INTEGER,
    quiz_type TEXT DEFAULT 'quiz',
    lesson_id TEXT,
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE IF NOT EXISTS quiz_questions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    quiz_id INTEGER NOT NULL,
    position INTEGER NOT NULL,
    question TEXT NOT NULL,
    options TEXT NOT NULL,
    correct_answer TEXT NOT NULL,
    points INTEGER NOT NULL DEFAULT 1,
    source_question_id TEXT,
    concept_id TEXT
);

CREATE TABLE IF NOT EXISTS quiz_submissions (
    submission_id INTEGER PRIMARY KEY AUTOINCREMENT,
    quiz_id INTEGER NOT NULL,
    student_id TEXT NOT NULL,
    score INTEGER NOT NULL,
    max_score INTEGER NOT NULL,
    answers TEXT,
    submitted_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE IF NOT EXISTS game_sessions (
    session_id TEXT PRIMARY KEY,
    student_id TEXT NOT NULL,
    game_id TEXT NOT NULL,
    level INTEGER NOT NULL,
    challenges TEXT NOT NULL,
    state TEXT NOT NULL,
    finished INTEGER NOT NULL DEFAULT 0,
    result TEXT,
    started_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE IF NOT EXISTS game_progress (
    student_id TEXT NOT NULL,
    game_id TEXT NOT NULL,
    level INTEGER NOT NULL,
    best_score INTEGER NOT NULL DEFAULT 0,
    stars INTEGER NOT NULL DEFAULT 0,
    plays INTEGER NOT NULL DEFAULT 0,
    updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    PRIMARY KEY (student_id, game_id, level)
);

CREATE TABLE IF NOT EXISTS student_rewards (
    student_id TEXT NOT NULL,
    badge_id TEXT NOT NULL,
    earned_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    PRIMARY KEY (student_id, badge_id)
);

-- A student can be in several teachers' classes (one row per teacher). students.teacher_id is kept
-- as the student's first teacher for backward compatibility; membership is decided by this table.
CREATE TABLE IF NOT EXISTS teacher_students (
    teacher_id TEXT NOT NULL,
    student_id TEXT NOT NULL,
    subject TEXT,
    roll_no TEXT,
    added_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    PRIMARY KEY (teacher_id, student_id)
);
CREATE INDEX IF NOT EXISTS idx_teacher_students_student ON teacher_students(student_id);

-- Where a learner stopped (chapter practice round, workbook page, quiz in progress) so they
-- can continue later on any device. Additive table; nothing else depends on it.
CREATE TABLE IF NOT EXISTS resume_state (
    student_id TEXT NOT NULL,
    key TEXT NOT NULL,
    label TEXT,
    state TEXT NOT NULL,
    updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    PRIMARY KEY (student_id, key)
);
CREATE INDEX IF NOT EXISTS idx_resume_student ON resume_state(student_id, updated_at);
"""


def now_utc() -> str:
    """UTC timestamp in the same format SQLite's CURRENT_TIMESTAMP produces."""
    return datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S")


class _LibsqlCursor:
    """libsql cursors keep a statement (and its read lock) alive after fetchone() until garbage
    collection, which blocks the next writer. Reading the full result first avoids that."""

    def __init__(self, cursor):
        self._cursor = cursor

    def execute(self, *args):
        self._cursor.execute(*args)
        return self

    def executemany(self, *args):
        self._cursor.executemany(*args)
        return self

    def executescript(self, *args):
        self._cursor.executescript(*args)
        return self

    def fetchone(self):
        rows = self._cursor.fetchall()
        return rows[0] if rows else None

    def __getattr__(self, name):
        return getattr(self._cursor, name)


class _LibsqlConnection:
    def __init__(self, connection):
        self._connection = connection

    def cursor(self):
        return _LibsqlCursor(self._connection.cursor())

    def execute(self, *args):
        return self.cursor().execute(*args)

    def __getattr__(self, name):
        return getattr(self._connection, name)


def _open_connection():
    if USE_REMOTE_DB:
        import libsql  # only needed for hosted storage
        return _LibsqlConnection(libsql.connect(database=REMOTE_DB_URL, auth_token=REMOTE_DB_TOKEN))
    return sqlite3.connect(DB_NAME, timeout=30)


class _PooledConnection:
    """One long-lived connection per worker thread, reused by every query.

    Opening a connection for every statement was the main cost of each request (and with hosted
    storage every open is a network handshake). Callers still call close(): here that only ends
    any transaction left open (rolled back, so a failed request never leaves locks or half-written
    data behind); the underlying connection stays open for the next query on this thread."""

    def __init__(self, raw):
        self._raw = raw

    def close(self):
        try:
            if getattr(self._raw, "in_transaction", False):
                self._raw.rollback()
        except Exception:
            _local.__dict__.pop("conn", None)  # broken connection: open a fresh one next time

    def cursor(self):
        return self._raw.cursor()

    def execute(self, *args):
        return self._raw.execute(*args)

    def __getattr__(self, name):
        return getattr(self._raw, name)


_local = threading.local()


def get_connection():
    conn = getattr(_local, "conn", None)
    if conn is not None and getattr(_local, "target", None) == (DB_NAME, USE_REMOTE_DB):
        return conn
    conn = _PooledConnection(_open_connection())
    _local.conn, _local.target = conn, (DB_NAME, USE_REMOTE_DB)
    return conn


def _is_dead_connection(exc):
    text = str(exc).lower()
    return isinstance(exc, sqlite3.ProgrammingError) and "closed" in text or any(
        word in text for word in ("stream", "connection closed", "connection reset", "broken pipe", "not open"))


def _run(fn):
    """Run fn(connection). If the reused connection has gone stale (hosted storage can drop idle
    connections), open a fresh one and retry once."""
    try:
        return fn(get_connection())
    except Exception as exc:
        if not _is_dead_connection(exc):
            raise
        _local.__dict__.pop("conn", None)
        return fn(get_connection())


def fetch_one(query, params=()):
    def go(connection):
        try:
            cursor = connection.cursor()
            cursor.execute(query, params)
            rows = cursor.fetchall()
            return rows[0] if rows else None
        finally:
            connection.close()
    return _run(go)


def fetch_all(query, params=()):
    def go(connection):
        try:
            cursor = connection.cursor()
            cursor.execute(query, params)
            return cursor.fetchall()
        finally:
            connection.close()
    return _run(go)


def fetch_dicts(query, params=()):
    """Like fetch_all but returns a list of dicts keyed by column name."""
    def go(connection):
        try:
            cursor = connection.cursor()
            cursor.execute(query, params)
            names = [d[0] for d in cursor.description or ()]
            return [dict(zip(names, row)) for row in cursor.fetchall()]
        finally:
            connection.close()
    return _run(go)


def fetch_dict(query, params=()):
    rows = fetch_dicts(query, params)
    return rows[0] if rows else None


def execute_commit(query, params=()):
    """Execute a write statement, commit it, and return the new row id."""
    def go(connection):
        try:
            cursor = connection.cursor()
            cursor.execute(query, params)
            connection.commit()
            return cursor.lastrowid
        finally:
            connection.close()
    return _run(go)


def _migrate(cursor):
    """Add columns introduced after a database was first created."""
    def columns(table):
        cursor.execute(f"PRAGMA table_info({table})")
        return {row[1] for row in cursor.fetchall()}

    additions = {
        "lessons": {"unit": "TEXT", "chapter_no": "INTEGER", "lesson_name_local": "TEXT",
                    "description": "TEXT", "sort_order": "INTEGER DEFAULT 0"},
        "concepts": {"sort_order": "INTEGER DEFAULT 0"},
        "questions": {"options": "TEXT", "visual": "TEXT", "solving_video_url": "TEXT",
                      "solving_video_title": "TEXT", "sort_order": "INTEGER DEFAULT 0"},
        "attempts": {"source": "TEXT DEFAULT 'practice'"},
        "game_attempts": {"level": "INTEGER DEFAULT 1"},
        "quizzes": {"quiz_type": "TEXT DEFAULT 'quiz'", "lesson_id": "TEXT"},
        "quiz_questions": {"source_question_id": "TEXT", "concept_id": "TEXT"},
        "quiz_submissions": {"correct_count": "INTEGER", "total_questions": "INTEGER", "client_ref": "TEXT"},
    }
    additions["attempts"]["client_ref"] = "TEXT"
    additions["game_attempts"]["client_ref"] = "TEXT"
    for table, cols in additions.items():
        existing = columns(table)
        for col, decl in cols.items():
            if col not in existing:
                cursor.execute(f"ALTER TABLE {table} ADD COLUMN {col} {decl}")

    # A submission sent twice (double tap, network retry, offline re-send) carries the same client_ref
    # and is stored only once.
    for table in ("attempts", "quiz_submissions", "game_attempts"):
        cursor.execute(f"CREATE UNIQUE INDEX IF NOT EXISTS idx_{table}_client_ref ON {table}(client_ref) "
                       "WHERE client_ref IS NOT NULL")
    cursor.execute("CREATE INDEX IF NOT EXISTS idx_quiz_submissions_student ON quiz_submissions(student_id)")
    cursor.execute("CREATE INDEX IF NOT EXISTS idx_assignment_targets_student ON assignment_targets(student_id)")
    _backfill_quiz_counts(cursor)

    # Preserve existing single-teacher links in the many-to-many table (idempotent).
    cursor.execute(
        "INSERT OR IGNORE INTO teacher_students (teacher_id, student_id, roll_no, added_at) "
        "SELECT teacher_id, student_id, roll_no, COALESCE(created_at, CURRENT_TIMESTAMP) FROM students "
        "WHERE teacher_id IS NOT NULL AND teacher_id != ''"
    )


def _backfill_quiz_counts(cursor):
    """Quiz submissions saved before correct_count/total_questions existed: grade the stored answers
    once against the quiz's questions and store the real counts (nothing is estimated)."""
    from answer_checker import check_answer

    cursor.execute("SELECT submission_id, quiz_id, answers FROM quiz_submissions "
                   "WHERE correct_count IS NULL OR total_questions IS NULL")
    pending = cursor.fetchall()
    for submission_id, quiz_id, answers in pending:
        cursor.execute("SELECT id, options, correct_answer FROM quiz_questions WHERE quiz_id = ?", (quiz_id,))
        questions = cursor.fetchall()
        given = json.loads(answers or "{}")
        correct = 0
        for qid, options, correct_answer in questions:
            value = given.get(str(qid))
            if value and check_answer(value, correct_answer, json.loads(options or "[]")):
                correct += 1
        cursor.execute("UPDATE quiz_submissions SET correct_count = ?, total_questions = ? WHERE submission_id = ?",
                       (correct, len(questions), submission_id))


def _seed_content(cursor):
    from content import CONTENT_VERSION, get_all_content

    cursor.execute("SELECT value FROM meta WHERE key = 'content_version'")
    row = cursor.fetchone()
    if row and row[0] == CONTENT_VERSION:
        return

    lessons, concepts, questions = get_all_content()
    for i, l in enumerate(lessons):
        cursor.execute(
            """
            INSERT INTO lessons (lesson_id, class, subject, unit, chapter_no, lesson_name, lesson_name_local,
                                 description, working_video_url, working_video_title, sort_order)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(lesson_id) DO UPDATE SET
                class=excluded.class, subject=excluded.subject, unit=excluded.unit,
                chapter_no=excluded.chapter_no, lesson_name=excluded.lesson_name,
                lesson_name_local=excluded.lesson_name_local, description=excluded.description,
                working_video_url=excluded.working_video_url,
                working_video_title=excluded.working_video_title, sort_order=excluded.sort_order
            """,
            (l["lesson_id"], l["class"], l["subject"], l.get("unit"), l.get("chapter_no"), l["lesson_name"],
             l.get("lesson_name_local"), l.get("description"), l.get("working_video_url"),
             l.get("working_video_title"), i),
        )
    for i, c in enumerate(concepts):
        cursor.execute(
            """
            INSERT INTO concepts (concept_id, lesson_id, name, objective, prerequisite, difficulty, sort_order)
            VALUES (?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(concept_id) DO UPDATE SET
                lesson_id=excluded.lesson_id, name=excluded.name, objective=excluded.objective,
                prerequisite=excluded.prerequisite, difficulty=excluded.difficulty, sort_order=excluded.sort_order
            """,
            (c["concept_id"], c["lesson_id"], c["name"], c.get("objective"), c.get("prerequisite"),
             c.get("difficulty", "Easy"), i),
        )
    for i, q in enumerate(questions):
        cursor.execute(
            """
            INSERT INTO questions (question_id, concept_id, question, question_type, expected_answer, hint,
                                   difficulty, options, visual, solving_video_url, solving_video_title, sort_order)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(question_id) DO UPDATE SET
                concept_id=excluded.concept_id, question=excluded.question, question_type=excluded.question_type,
                expected_answer=excluded.expected_answer, hint=excluded.hint, difficulty=excluded.difficulty,
                options=excluded.options, visual=excluded.visual, solving_video_url=excluded.solving_video_url,
                solving_video_title=excluded.solving_video_title, sort_order=excluded.sort_order
            """,
            (q["question_id"], q["concept_id"], q["question"], q["question_type"], q["expected_answer"],
             q.get("hint"), q.get("difficulty", "Easy"),
             json.dumps(q["options"], ensure_ascii=False) if q.get("options") else None,
             q.get("visual"), q.get("solving_video_url"), q.get("solving_video_title"), i),
        )
    cursor.execute(
        "INSERT INTO meta (key, value) VALUES ('content_version', ?) "
        "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
        (CONTENT_VERSION,),
    )


# Bump when SCHEMA/_migrate change. A database already at this version skips the schema and
# migration work on startup (each step is a network round trip with hosted storage).
SCHEMA_VERSION = "2026-12-accuracy-1"


def init_db():
    connection = get_connection()
    try:
        cursor = connection.cursor()
        if not USE_REMOTE_DB:
            cursor.execute("PRAGMA journal_mode=WAL")
        current = None
        try:
            cursor.execute("SELECT key, value FROM meta WHERE key IN ('schema_version', 'content_version')")
            current = dict(cursor.fetchall())
        except Exception:
            current = None  # brand-new database: no meta table yet
        from content import CONTENT_VERSION
        if current and current.get("schema_version") == SCHEMA_VERSION and current.get("content_version") == CONTENT_VERSION:
            return
        cursor.executescript(SCHEMA)
        _migrate(cursor)
        _seed_content(cursor)
        cursor.execute("INSERT INTO meta (key, value) VALUES ('schema_version', ?) "
                       "ON CONFLICT(key) DO UPDATE SET value = excluded.value", (SCHEMA_VERSION,))
        connection.commit()
    finally:
        connection.close()


init_db()
