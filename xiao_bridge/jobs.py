"""Short-lived SQLite handoff between the listener and a trusted local price reader."""

from contextlib import closing, contextmanager
import json
import sqlite3
from uuid import uuid4

from .bridge import ASK_AGAIN, MAX_BODY, PLATFORM_NAME, compare_observation, handoff_message


class Jobs:
    def __init__(self, path):
        self.path = path
        path.parent.mkdir(parents=True, exist_ok=True)
        with self._db() as conn:
            conn.execute("""CREATE TABLE IF NOT EXISTS voice_jobs (
                id TEXT PRIMARY KEY, text TEXT NOT NULL, expires INTEGER NOT NULL,
                kind TEXT, response TEXT)""")
            conn.execute("""CREATE TABLE IF NOT EXISTS voice_tool_lease (
                slot INTEGER PRIMARY KEY CHECK (slot = 1), token TEXT NOT NULL,
                until REAL NOT NULL, wait_seconds INTEGER NOT NULL, job_id TEXT)""")
            conn.execute("""CREATE TABLE IF NOT EXISTS voice_turn_source (
                slot INTEGER PRIMARY KEY REFERENCES voice_tool_lease(slot) ON DELETE CASCADE,
                transcript TEXT NOT NULL)""")
            conn.execute("""CREATE TABLE IF NOT EXISTS voice_job_source (
                job_id TEXT PRIMARY KEY REFERENCES voice_jobs(id) ON DELETE CASCADE,
                transcript TEXT NOT NULL)""")
            conn.execute("""CREATE TABLE IF NOT EXISTS voice_web_jobs (
                job_id TEXT PRIMARY KEY REFERENCES voice_jobs(id) ON DELETE CASCADE,
                request TEXT NOT NULL, claimed INTEGER NOT NULL DEFAULT 0,
                started INTEGER NOT NULL DEFAULT 0, announced INTEGER NOT NULL DEFAULT 0)""")
            conn.execute("""CREATE TABLE IF NOT EXISTS voice_purchase_jobs (
                job_id TEXT PRIMARY KEY REFERENCES voice_jobs(id) ON DELETE CASCADE)""")
            conn.execute("""CREATE TABLE IF NOT EXISTS voice_purchase_permission (
                token TEXT PRIMARY KEY)""")
            conn.execute("""CREATE TABLE IF NOT EXISTS voice_web_stage (
                job_id TEXT PRIMARY KEY REFERENCES voice_jobs(id) ON DELETE CASCADE,
                stage TEXT NOT NULL)""")
            conn.execute("""CREATE TABLE IF NOT EXISTS voice_job_executor (
                job_id TEXT PRIMARY KEY REFERENCES voice_jobs(id) ON DELETE CASCADE,
                target TEXT NOT NULL, mode TEXT NOT NULL CHECK(mode IN ('thread','subagent','legacy')))""")


    @contextmanager
    def _db(self):
        with closing(sqlite3.connect(self.path, timeout=2)) as conn, conn:
            conn.execute("PRAGMA secure_delete = ON")
            conn.execute("PRAGMA foreign_keys = ON")
            yield conn

    def submit(self, text, now, wait_seconds):
        job_id = uuid4().hex
        with self._db() as conn:
            conn.execute("DELETE FROM voice_jobs WHERE expires <= ?", (now,))
            conn.execute("INSERT INTO voice_jobs VALUES (?, ?, ?, NULL, NULL)",
                         (job_id, text, now + wait_seconds))
        return job_id

    def pending(self, now):
        with self._db() as conn:
            conn.execute("DELETE FROM voice_jobs WHERE expires <= ?", (now,))
            rows = conn.execute("SELECT id, text, expires FROM voice_jobs WHERE kind IS NULL ORDER BY expires")
            return [dict(id=ident, query=query, expires_at=expires, scope="read_only_shopping")
                    for ident, query, expires in rows]

    def complete(self, job_id, kind, data, now):
        if kind == "observation":
            compare_observation(data, now=now)
        elif kind == "browser_report":
            def valid_prices(prices):
                return isinstance(prices, dict) and all(k in PLATFORM_NAME and type(v) is int
                                                       and 0 < v <= 100_000_000 for k, v in prices.items())
            if (not isinstance(data, dict) or set(data) not in ({"totals", "ordered"}, {"totals", "ordered", "references"})
                    or data["ordered"] is not False or not valid_prices(data["totals"])
                    or not valid_prices(data.get("references", {}))):
                raise ValueError("invalid browser report")
        elif not (kind in {"unavailable", "shopping_chat_busy", "shopping_chat_failed", "shopping_chat_timeout"} and data is None
                  or kind == "clarify" and isinstance(data, str) and data in ASK_AGAIN):
            raise ValueError("invalid response kind")
        response = json.dumps(data, ensure_ascii=False, separators=(",", ":"))
        if len(response.encode("utf-8")) > MAX_BODY:
            raise ValueError("response too large")
        with self._db() as conn:
            count = conn.execute("""UPDATE voice_jobs SET kind = ?, response = ?, text = ''
                WHERE id = ? AND expires > ? AND kind IS NULL""", (kind, response, job_id, now)).rowcount
            if count == 1:
                conn.execute("DELETE FROM voice_job_source WHERE job_id=?", (job_id,))
        if count != 1:
            raise ValueError("request does not exist, expired, or already answered")

    def take(self, job_id, now):
        with self._db() as conn:
            conn.execute("BEGIN IMMEDIATE")
            row = conn.execute("SELECT expires, kind, response FROM voice_jobs WHERE id = ?", (job_id,)).fetchone()
            if row is not None:
                expires, kind, response = row
                if now < expires and kind is None:
                    return None
                conn.execute("DELETE FROM voice_jobs WHERE id = ?", (job_id,))
                if now < expires:
                    return kind, json.loads(response)
        return "expired", None

    def cancel(self, job_id):
        with self._db() as conn:
            conn.execute("DELETE FROM voice_jobs WHERE id = ?", (job_id,))

    def arm_voice_tool(self, now, until, wait_seconds, *, purchase_allowed=False, transcript=None):
        token = uuid4().hex
        with self._db() as conn:
            conn.execute("BEGIN IMMEDIATE")
            conn.execute("DELETE FROM voice_tool_lease WHERE until <= ?", (now,))
            conn.execute("INSERT INTO voice_tool_lease VALUES (1, ?, ?, ?, NULL)",
                         (token, until, wait_seconds))
            if transcript is not None:
                conn.execute("INSERT INTO voice_turn_source VALUES (1, ?)", (transcript,))
            conn.execute("DELETE FROM voice_purchase_permission")
            if purchase_allowed:
                conn.execute("INSERT INTO voice_purchase_permission VALUES (?)", (token,))
        return token

    def revoke_voice_tool(self, token, *, cancel_purchase=False):
        with self._db() as conn:
            conn.execute("UPDATE voice_tool_lease SET until = 0 WHERE token = ?", (token,))
            conn.execute("""DELETE FROM voice_turn_source WHERE slot =
                (SELECT slot FROM voice_tool_lease WHERE token = ?)""", (token,))
            if cancel_purchase:
                conn.execute("""DELETE FROM voice_purchase_jobs WHERE job_id =
                             (SELECT job_id FROM voice_tool_lease WHERE token = ?)""", (token,))
            conn.execute("DELETE FROM voice_purchase_permission WHERE token = ?", (token,))

    def voice_tool_job(self, token):
        with self._db() as conn:
            row = conn.execute("SELECT job_id FROM voice_tool_lease WHERE token = ?", (token,)).fetchone()
        return row[0] if row else None

    def finish_voice_tool(self, token):
        with self._db() as conn:
            conn.execute("BEGIN IMMEDIATE")
            row = conn.execute("SELECT job_id FROM voice_tool_lease WHERE token = ?", (token,)).fetchone()
            conn.execute("DELETE FROM voice_tool_lease WHERE token = ?", (token,))
            conn.execute("DELETE FROM voice_purchase_permission WHERE token = ?", (token,))
            return row[0] if row is not None else None

    def submit_from_model(self, text, now, *, request=None, purchase=False):
        """At most one read-only shopping request per live voice turn, and no duplicate job."""
        with self._db() as conn:
            conn.execute("BEGIN IMMEDIATE")
            lease = conn.execute("SELECT until, wait_seconds, job_id, token FROM voice_tool_lease WHERE slot = 1").fetchone()
            if not lease or now >= lease[0]:
                return {"status": "voice_session_inactive", "message": "当前不在已授权的音箱语音轮次，没有创建比价请求。"}
            if lease[2]:
                return {"status": "already_queued", "request_id": lease[2], "message": "本轮已发起比价，不要重复提交。"}
            if purchase and not conn.execute("SELECT 1 FROM voice_purchase_permission WHERE token=?",
                                            (lease[3],)).fetchone():
                return {"status": "purchase_not_authorized", "message": "本轮未明确授权购买；可以提交只读查价。"}
            conn.execute("DELETE FROM voice_jobs WHERE expires <= ?", (now,))
            if conn.execute("SELECT 1 FROM voice_jobs LIMIT 1").fetchone():
                return {"status": "busy", "message": "上一条比价正在处理，没有创建新请求。"}
            job_id = uuid4().hex
            conn.execute("INSERT INTO voice_jobs VALUES (?, ?, ?, NULL, NULL)", (job_id, text, int(now) + lease[1]))
            if request is not None:
                conn.execute("INSERT INTO voice_web_jobs(job_id, request) VALUES (?, ?)",
                             (job_id, json.dumps(request, ensure_ascii=False)))
                # The original transcript comes only from the listener that
                # armed this turn. It is not an MCP/model-supplied argument.
                conn.execute("""INSERT INTO voice_job_source (job_id, transcript)
                                SELECT ?, transcript FROM voice_turn_source WHERE slot = 1""", (job_id,))
                if purchase is True:
                    conn.execute("INSERT INTO voice_purchase_jobs VALUES (?)", (job_id,))
            conn.execute("UPDATE voice_tool_lease SET job_id = ? WHERE slot = 1", (job_id,))
        return {"status": "queued", "request_id": job_id, "intent": "purchase" if purchase else "quote",
                "request": request, "executor": "本轮购物执行器", "quote_verified": False,
                "message": handoff_message(request, purchase)}

    def web_transcript(self, job_id, now):
        with self._db() as conn:
            row = conn.execute("""SELECT s.transcript FROM voice_job_source s
                JOIN voice_jobs j ON j.id=s.job_id
                JOIN voice_web_jobs w ON w.job_id=j.id
                WHERE j.id=? AND j.expires>? AND j.kind IS NULL AND w.claimed=1""", (job_id, now)).fetchone()
        return row[0] if row else None

    def allows_purchase(self, job_id, now):
        with self._db() as conn:
            return conn.execute("""SELECT 1 FROM voice_purchase_jobs p JOIN voice_jobs j
                ON p.job_id=j.id WHERE j.id=? AND j.kind IS NULL AND j.expires>?""",
                (job_id, now)).fetchone() is not None

    def revoke_purchase(self, job_id):
        with self._db() as conn:
            conn.execute("DELETE FROM voice_purchase_jobs WHERE job_id=?", (job_id,))

    def claim_web(self, now):
        with self._db() as conn:
            conn.execute("BEGIN IMMEDIATE")
            row = conn.execute("""SELECT w.job_id, w.request FROM voice_web_jobs AS w
                JOIN voice_jobs AS j ON j.id = w.job_id
                WHERE w.claimed = 0 AND j.kind IS NULL AND j.expires > ?
                ORDER BY j.expires LIMIT 1""", (now,)).fetchone()
            if not row:
                return None
            conn.execute("UPDATE voice_web_jobs SET claimed = 1 WHERE job_id = ?", (row[0],))
        return row[0], json.loads(row[1])

    def start_web(self, job_id, now, stage=None):
        with self._db() as conn:
            ok = bool(conn.execute("""UPDATE voice_web_jobs SET started = 1 WHERE job_id = ?
                AND claimed = 1 AND EXISTS (SELECT 1 FROM voice_jobs WHERE id = ?
                    AND kind IS NULL AND expires > ?)""", (job_id, job_id, now)).rowcount)
            if ok and stage in {"search", "coupon", "checkout"}:
                conn.execute("INSERT OR REPLACE INTO voice_web_stage VALUES (?,?)", (job_id, stage))
            return ok

    def web_active(self, job_id, now):
        with self._db() as conn:
            return bool(conn.execute("""SELECT 1 FROM voice_jobs j JOIN voice_web_jobs w
                 ON j.id=w.job_id WHERE j.id=? AND j.expires>? AND j.kind IS NULL AND w.claimed=1""",
                 (job_id, now)).fetchone())

    def web_status(self, job_id):
        with self._db() as conn:
            row = conn.execute("""SELECT w.request, w.started, t.stage, p.job_id, e.target, e.mode
                FROM voice_web_jobs w LEFT JOIN voice_web_stage t ON t.job_id=w.job_id
                LEFT JOIN voice_purchase_jobs p ON p.job_id=w.job_id
                LEFT JOIN voice_job_executor e ON e.job_id=w.job_id WHERE w.job_id=?""",
                (job_id,)).fetchone()
        if not row:
            return None
        return {"request_id": job_id, "request": json.loads(row[0]),
                "stage": (row[2] or "search") if row[1] else "queued",
                "purchase_authorized": bool(row[3]), "execution_thread": row[4], "executor": row[5]}

    def assign_web_executor(self, job_id, now, target, mode):
        with self._db() as conn:
            return bool(conn.execute("""INSERT OR IGNORE INTO voice_job_executor (job_id,target,mode)
                SELECT j.id,?,? FROM voice_jobs j JOIN voice_web_jobs w ON j.id=w.job_id
                WHERE j.id=? AND j.expires>? AND j.kind IS NULL AND w.claimed=1 AND w.started=0""",
                (target, mode, job_id, now)).rowcount)

    def take_web_progress(self, job_id, now):
        with self._db() as conn:
            row = conn.execute("""SELECT COALESCE(s.stage,'search'),w.announced
                FROM voice_web_jobs w JOIN voice_jobs j ON j.id=w.job_id
                LEFT JOIN voice_web_stage s ON s.job_id=w.job_id
                WHERE w.job_id=? AND w.started=1 AND j.kind IS NULL AND j.expires>?""", (job_id, now)).fetchone()
            if not row:
                return None
            stage, announced = row
            rank = {"search": 1, "coupon": 2, "checkout": 3}.get(stage, 0)
            if rank > announced and conn.execute("""UPDATE voice_web_jobs SET announced=?
                WHERE job_id=? AND announced < ? AND EXISTS (SELECT 1 FROM voice_jobs
                WHERE id=? AND kind IS NULL AND expires>?)""", (rank, job_id, rank, job_id, now)).rowcount:
                return stage
        return None
