"""Copy accounts and progress from a SQLite file into the configured LearnVerse database.

Additive only: rows are inserted with INSERT OR IGNORE, so nothing in the target is changed or
deleted and running it twice copies nothing new. The target is whatever database.py is set up to
use (Turso when TURSO_DATABASE_URL and TURSO_AUTH_TOKEN are set, otherwise LEARNVERSE_DB).
Curriculum tables are not copied (the server seeds them itself).

Usage (from the backend folder):
    python tools/copy_sqlite_to_db.py path/to/source.db            # dry run: show what would be copied
    python tools/copy_sqlite_to_db.py path/to/source.db --apply    # copy
"""
import os
import sqlite3
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import database  # noqa: E402  (creates/migrates the target schema)

# Parents before children, so references point at rows that already exist.
TABLES = ["teachers", "students", "teacher_students", "attempts", "game_attempts", "game_sessions",
          "game_progress", "student_rewards", "assignments", "assignment_targets", "quizzes", "quiz_questions",
          "quiz_submissions", "resume_state"]


def columns(conn, table):
    return [r[1] for r in conn.execute(f"PRAGMA table_info({table})").fetchall()]


def main(argv):
    if not argv or argv[0].startswith("-"):
        print(__doc__)
        return 2
    source, apply = argv[0], "--apply" in argv
    if not os.path.exists(source):
        print(f"Source not found: {source}")
        return 2
    src = sqlite3.connect(source)
    target = database.get_connection()
    print("Target:", database.storage_info())
    total = 0
    try:
        cur = target.cursor()
        for table in TABLES:
            src_cols = columns(src, table)
            cur.execute(f"PRAGMA table_info({table})")
            dst_cols = {r[1] for r in cur.fetchall()}
            cols = [c for c in src_cols if c in dst_cols]
            rows = src.execute(f"SELECT {', '.join(cols)} FROM {table}").fetchall()
            added = 0
            if apply and rows:
                sql = f"INSERT OR IGNORE INTO {table} ({', '.join(cols)}) VALUES ({', '.join('?' * len(cols))})"
                for row in rows:
                    cur.execute(sql, tuple(row))
                    added += max(cur.rowcount, 0)
            total += added
            print(f"{table:20s} source rows {len(rows):6d}" + (f"   inserted {added}" if apply else ""))
        if apply:
            target.commit()
    finally:
        target.close()
        src.close()
    print("Inserted", total, "rows." if apply else "(dry run: add --apply to copy)")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
