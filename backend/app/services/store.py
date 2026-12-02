import json
import sqlite3
from contextlib import contextmanager
from uuid import uuid4

from fastapi import HTTPException

from app.engines.shared import seoul_now

ACTIVE = ("running", "waiting")
TERMINAL = ("completed", "failed", "interrupted")


def json_data(value):
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"))


def require(row):
    if row is None:
        raise HTTPException(404, "항목을 찾을 수 없습니다.")
    return row


def view_run(row):
    run = dict(row)
    for field in ("questions", "sources", "usage"):
        run[field] = json.loads(run[field]) if run[field] else None
    return run


class Store:
    def __init__(self, path):
        self.path = path

    @contextmanager
    def connection(self, write=False):
        connection = sqlite3.connect(self.path, timeout=5)
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA foreign_keys = ON")
        try:
            # Keep a consistent snapshot for conversation metadata and its runs.
            connection.execute("BEGIN IMMEDIATE" if write else "BEGIN")
            yield connection
            connection.commit()
        except BaseException:
            connection.rollback()
            raise
        finally:
            connection.close()

    def setup(self):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self.connection(write=True) as conn:
            conn.executescript("""
                PRAGMA journal_mode=WAL;
                CREATE TABLE IF NOT EXISTS conversations (
                    id TEXT PRIMARY KEY, mode TEXT NOT NULL, title TEXT NOT NULL,
                    created_at TEXT NOT NULL, updated_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS runs (
                    id TEXT PRIMARY KEY, conversation_id TEXT NOT NULL REFERENCES conversations(id),
                    engine TEXT NOT NULL, comparison_id TEXT, retry_of TEXT REFERENCES runs(id),
                    status TEXT NOT NULL, question TEXT NOT NULL, answer TEXT, questions TEXT,
                    model TEXT NOT NULL, report TEXT, sources TEXT NOT NULL DEFAULT '[]',
                    search_calls INTEGER NOT NULL DEFAULT 0, processing_ms INTEGER NOT NULL DEFAULT 0,
                    usage TEXT, error TEXT, created_at TEXT NOT NULL, updated_at TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS runs_conversation ON runs(conversation_id, engine);
                CREATE UNIQUE INDEX IF NOT EXISTS active_engine ON runs(conversation_id, engine)
                    WHERE status IN ('running', 'waiting');
                CREATE TABLE IF NOT EXISTS events (
                    id INTEGER PRIMARY KEY AUTOINCREMENT, conversation_id TEXT NOT NULL REFERENCES conversations(id),
                    run_id TEXT NOT NULL REFERENCES runs(id), engine TEXT NOT NULL, comparison_id TEXT,
                    type TEXT NOT NULL, node TEXT, data TEXT NOT NULL, created_at TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS events_conversation ON events(conversation_id, id);
                CREATE TABLE IF NOT EXISTS pending_run_deletions (
                    run_id TEXT PRIMARY KEY, conversation_id TEXT NOT NULL, engine TEXT NOT NULL
                );
            """)
        with self.connection(write=True) as conn:
            for run in conn.execute("SELECT * FROM runs WHERE status='running'").fetchall():
                message = "서버가 재시작되어 실행이 중단되었습니다. 새 실행으로 다시 시도할 수 있습니다."
                self._finish(conn, dict(run), "interrupted", "run_interrupted", {"error": message}, run["processing_ms"])

    def create(self, mode):
        now = seoul_now()
        identifier = uuid4().hex
        with self.connection(write=True) as conn:
            conn.execute("INSERT INTO conversations VALUES (?, ?, ?, ?, ?)", (identifier, mode, "새 대화", now, now))
        return self.conversation(identifier)

    def list_conversations(self):
        with self.connection() as conn:
            return [dict(row) for row in conn.execute("SELECT * FROM conversations ORDER BY updated_at DESC, rowid DESC")]

    def conversation_exists(self, identifier):
        with self.connection() as conn:
            return conn.execute("SELECT 1 FROM conversations WHERE id=?", (identifier,)).fetchone() is not None

    def delete_conversation(self, identifier):
        with self.connection(write=True) as conn:
            # Remove the visible history and persist the engine cleanup work together.
            conn.execute(
                """INSERT OR IGNORE INTO pending_run_deletions (run_id, conversation_id, engine)
                   SELECT id, conversation_id, engine FROM runs WHERE conversation_id=?""", (identifier,),
            )
            conn.execute("DELETE FROM events WHERE conversation_id=?", (identifier,))
            conn.execute("DELETE FROM runs WHERE conversation_id=?", (identifier,))
            conn.execute("DELETE FROM conversations WHERE id=?", (identifier,))
            return [row["run_id"] for row in conn.execute(
                "SELECT run_id FROM pending_run_deletions WHERE conversation_id=?", (identifier,),
            )]

    def pending_run_deletions(self):
        with self.connection() as conn:
            return [dict(row) for row in conn.execute("SELECT run_id AS id, conversation_id, engine FROM pending_run_deletions")]

    def finish_run_deletion(self, identifier):
        with self.connection(write=True) as conn:
            conn.execute("DELETE FROM pending_run_deletions WHERE run_id=?", (identifier,))

    def conversation(self, identifier):
        with self.connection() as conn:
            conversation = dict(require(conn.execute("SELECT * FROM conversations WHERE id=?", (identifier,)).fetchone()))
            conversation["runs"] = [
                view_run(row) for row in conn.execute("SELECT * FROM runs WHERE conversation_id=? ORDER BY rowid", (identifier,))
            ]
        return conversation

    def run(self, identifier):
        with self.connection() as conn:
            return view_run(require(conn.execute("SELECT * FROM runs WHERE id=?", (identifier,)).fetchone()))

    def _insert(self, conn, conversation_id, engine, question, model, comparison_id=None, retry_of=None, now=None):
        now = now or seoul_now()
        identifier = uuid4().hex
        try:
            conn.execute(
                """INSERT INTO runs (id, conversation_id, engine, comparison_id, retry_of, status,
                   question, model, created_at, updated_at) VALUES (?, ?, ?, ?, ?, 'running', ?, ?, ?, ?)""",
                (identifier, conversation_id, engine, comparison_id, retry_of, question, model, now, now),
            )
        except sqlite3.IntegrityError:
            raise HTTPException(409, "이 엔진에 실행 중이거나 답변을 기다리는 조사가 있습니다.") from None
        return view_run(conn.execute("SELECT * FROM runs WHERE id=?", (identifier,)).fetchone())

    def start(self, conversation_id, question, engine, model):
        with self.connection(write=True) as conn:
            conversation = require(conn.execute("SELECT * FROM conversations WHERE id=?", (conversation_id,)).fetchone())
            mode = conversation["mode"]
            has_runs = conn.execute("SELECT 1 FROM runs WHERE conversation_id=? LIMIT 1", (conversation_id,)).fetchone()
            if mode == "compare" and not has_runs:
                if engine:
                    raise HTTPException(409, "비교 대화의 첫 질문은 두 엔진에 함께 전송해 주세요.")
                engines, pair = ("adk", "langgraph"), uuid4().hex
            elif mode == "compare":
                if engine is None:
                    raise HTTPException(409, "후속 질문을 보낼 엔진을 선택해 주세요.")
                engines, pair = (engine,), None
            else:
                if engine not in (None, mode):
                    raise HTTPException(409, "이 대화에 연결된 엔진을 선택해 주세요.")
                engines, pair = (mode,), None
            now = seoul_now()
            runs = [self._insert(conn, conversation_id, name, question, model, pair, now=now) for name in engines]
            title = conversation["title"] if has_runs else " ".join(question.split())[:72]
            conn.execute("UPDATE conversations SET title=?, updated_at=? WHERE id=?", (title, now, conversation_id))
            return runs

    def claim_answer(self, identifier, answer, model):
        with self.connection(write=True) as conn:
            row = require(conn.execute("SELECT * FROM runs WHERE id=?", (identifier,)).fetchone())
            if row["status"] != "waiting":
                raise HTTPException(409, "이 실행은 현재 확인 답변을 받고 있지 않습니다.")
            if row["model"] != model:
                raise HTTPException(409, "설정 모델이 변경되었습니다. 이전 GOOGLE_MODEL로 서버를 다시 시작해 주세요.")
            now = seoul_now()
            conn.execute("UPDATE runs SET status='running', answer=?, updated_at=? WHERE id=?", (answer, now, identifier))
            row = conn.execute("SELECT * FROM runs WHERE id=?", (identifier,)).fetchone()
            self._event(conn, row, "clarification_answered", None, {})
            return view_run(row)

    def retry(self, identifier, model):
        with self.connection(write=True) as conn:
            row = require(conn.execute("SELECT * FROM runs WHERE id=?", (identifier,)).fetchone())
            if row["status"] not in ("failed", "interrupted"):
                raise HTTPException(409, "실패하거나 중단된 실행만 재시도할 수 있습니다.")
            latest = conn.execute(
                "SELECT id FROM runs WHERE conversation_id=? AND engine=? ORDER BY rowid DESC LIMIT 1",
                (row["conversation_id"], row["engine"]),
            ).fetchone()
            if latest["id"] != identifier:
                raise HTTPException(409, "가장 최근 실행에서 재시도해 주세요.")
            return self._insert(conn, row["conversation_id"], row["engine"], row["question"],
                                model, row["comparison_id"], retry_of=identifier)

    def history(self, run):
        with self.connection() as conn:
            rows = conn.execute(
                """SELECT question, answer, report FROM runs
                   WHERE conversation_id=? AND engine=? AND status='completed'
                   AND rowid < (SELECT rowid FROM runs WHERE id=?) ORDER BY rowid DESC LIMIT 2""",
                (run["conversation_id"], run["engine"], run["id"]),
            ).fetchall()
        return [
            {"request": row["question"], "answer": row["answer"], "report_excerpt": row["report"][:2400]}
            for row in reversed(rows)
        ]

    def _event(self, conn, run, kind, node, data):
        now = seoul_now()
        conn.execute(
            """INSERT INTO events (conversation_id, run_id, engine, comparison_id, type, node, data, created_at)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
            (run["conversation_id"], run["id"], run["engine"], run["comparison_id"], kind, node, json_data(data), now),
        )
        conn.execute("UPDATE conversations SET updated_at=? WHERE id=?", (now, run["conversation_id"]))

    def emit(self, run, kind, node, data, elapsed):
        with self.connection(write=True) as conn:
            updated = conn.execute("UPDATE runs SET processing_ms=?, updated_at=? WHERE id=?", (elapsed, seoul_now(), run["id"]))
            if not updated.rowcount:
                return
            self._event(conn, run, kind, node, {key: value for key, value in data.items() if key != "sources"})
            if kind == "tool_started":
                conn.execute("UPDATE runs SET search_calls=search_calls+1 WHERE id=?", (run["id"],))
            if kind == "tool_completed":
                conn.execute("UPDATE runs SET sources=? WHERE id=?", (json_data(data["sources"]), run["id"]))
            if kind == "model_usage":
                row = conn.execute("SELECT usage FROM runs WHERE id=?", (run["id"],)).fetchone()
                usage = json.loads(row["usage"] or "{}")
                for key, count in data.items():
                    usage[key] = usage.get(key, 0) + count
                conn.execute("UPDATE runs SET usage=? WHERE id=?", (json_data(usage), run["id"]))

    def _finish(self, conn, run, status, kind, data, elapsed, node=None):
        updated = conn.execute(
            """UPDATE runs SET status=?, processing_ms=?, updated_at=?, error=?,
               questions=COALESCE(?, questions), report=COALESCE(?, report) WHERE id=?""",
            (status, elapsed, seoul_now(), data.get("error"),
             json_data(data["questions"]) if "questions" in data else None, data.get("report"), run["id"]),
        )
        if updated.rowcount:
            self._event(conn, run, kind, node, {key: value for key, value in data.items() if key != "report"})

    def finish(self, run, status, kind, data, elapsed, node=None):
        with self.connection(write=True) as conn:
            self._finish(conn, run, status, kind, data, elapsed, node)

    def events(self, *, column, identifier, after=0, limit=100):
        # Both interpolated values are fixed server-side identifiers.
        column = {"conversation_id": "conversation_id", "run_id": "run_id"}[column]
        with self.connection() as conn:
            rows = conn.execute(
                f"SELECT * FROM events WHERE {column}=? AND id>? ORDER BY id LIMIT ?", (identifier, after, limit),
            ).fetchall()
        return [dict(row) | {"data": json.loads(row["data"])} for row in rows]
