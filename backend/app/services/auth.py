import asyncio
import hashlib
import hmac
import re
import secrets
from time import time

from fastapi import HTTPException
from fastapi.concurrency import run_in_threadpool

SESSION_COOKIE = "research_lab_session"
SESSION_SECONDS = 12 * 60 * 60
ATTEMPT_LIMIT = 10
ATTEMPT_WINDOW = 5 * 60
USERNAME = re.compile(r"[a-z0-9_.-]{1,64}")


def derive_password(password: str, salt: bytes) -> bytes:
    return hashlib.scrypt(password.encode("utf-8"), salt=salt, n=2**15, r=8, p=3,
                          dklen=32, maxmem=64 * 1024 * 1024)


def token_digest(token: str) -> bytes:
    return hashlib.sha256(token.encode("utf-8")).digest()


class AuthService:
    def __init__(self, store):
        self.store = store
        self.password_slots = asyncio.Semaphore(2)
        self.dummy_salt = secrets.token_bytes(16)
        self.dummy_hash = secrets.token_bytes(32)

    def setup(self):
        self.store.path.parent.mkdir(parents=True, exist_ok=True)
        with self.store.connection(write=True) as conn:
            conn.executescript("""
                BEGIN IMMEDIATE;
                CREATE TABLE IF NOT EXISTS auth_accounts (
                    slot TEXT PRIMARY KEY NOT NULL CHECK (slot = 'owner'),
                    username TEXT NOT NULL UNIQUE,
                    salt BLOB NOT NULL,
                    password_hash BLOB NOT NULL
                );
                CREATE TABLE IF NOT EXISTS auth_sessions (
                    token_hash BLOB PRIMARY KEY,
                    account_slot TEXT NOT NULL REFERENCES auth_accounts(slot) ON DELETE CASCADE,
                    expires_at INTEGER NOT NULL
                );
                CREATE INDEX IF NOT EXISTS auth_sessions_expiry ON auth_sessions(expires_at);
                CREATE TABLE IF NOT EXISTS auth_login_attempts (
                    client TEXT PRIMARY KEY, attempts INTEGER NOT NULL, expires_at INTEGER NOT NULL
                );
                CREATE INDEX IF NOT EXISTS auth_login_attempts_expiry ON auth_login_attempts(expires_at);

                -- Retire the second account from earlier databases and cascade its sessions.
                DELETE FROM auth_accounts WHERE slot IS NOT 'owner';
            """)

    def set_account(self, username: str, password: str):
        username = username.strip().lower()
        if not USERNAME.fullmatch(username):
            raise ValueError("아이디에는 영문자, 숫자, 마침표, 밑줄, 하이픈을 1–64자로 입력해 주세요.")
        if not 6 <= len(password) <= 256 or not password.strip():
            raise ValueError("비밀번호는 6–256자로 입력해 주세요.")
        salt = secrets.token_bytes(16)
        password_hash = derive_password(password, salt)
        with self.store.connection(write=True) as conn:
            conn.execute("""
                INSERT INTO auth_accounts (slot, username, salt, password_hash) VALUES ('owner', ?, ?, ?)
                ON CONFLICT(slot) DO UPDATE SET username=excluded.username, salt=excluded.salt,
                    password_hash=excluded.password_hash
            """, (username, salt, password_hash))
            conn.execute("DELETE FROM auth_sessions WHERE account_slot='owner'")
        return username

    def check_attempt(self, client: str):
        now = int(time())
        with self.store.connection(write=True) as conn:
            conn.execute("DELETE FROM auth_login_attempts WHERE expires_at<=?", (now,))
            row = conn.execute("SELECT attempts, expires_at FROM auth_login_attempts WHERE client=?", (client,)).fetchone()
            if row is not None and row["attempts"] >= ATTEMPT_LIMIT:
                raise HTTPException(429, "로그인 시도가 너무 많습니다. 잠시 후 다시 시도해 주세요.",
                                    headers={"Retry-After": str(row["expires_at"] - now)})
            conn.execute("""
                INSERT INTO auth_login_attempts (client, attempts, expires_at) VALUES (?, 1, ?)
                ON CONFLICT(client) DO UPDATE SET attempts=attempts+1
            """, (client, now + ATTEMPT_WINDOW))

    async def login(self, username: str, password: str, client: str, previous_token: str | None):
        self.check_attempt(client)
        if self.password_slots.locked():
            raise HTTPException(429, "로그인 요청을 처리 중입니다. 잠시 후 다시 시도해 주세요.",
                                headers={"Retry-After": "1"})
        with self.store.connection() as conn:
            row = conn.execute("""
                SELECT username, salt, password_hash FROM auth_accounts WHERE slot='owner' AND username=?
            """, (username.strip().lower(),)).fetchone()
        async with self.password_slots:
            candidate = await run_in_threadpool(derive_password, password, row["salt"] if row else self.dummy_salt)
        denied = HTTPException(401, "아이디 또는 비밀번호가 올바르지 않습니다.")
        if not hmac.compare_digest(candidate, row["password_hash"] if row else self.dummy_hash) or row is None:
            raise denied

        token = secrets.token_urlsafe(32)
        now = int(time())
        with self.store.connection(write=True) as conn:
            conn.execute("DELETE FROM auth_sessions WHERE expires_at<=?", (now,))
            # Reject a password verification that ran concurrently with an account rotation.
            inserted = conn.execute("""
                INSERT INTO auth_sessions (token_hash, account_slot, expires_at)
                SELECT ?, slot, ? FROM auth_accounts WHERE slot='owner' AND username=? AND password_hash=?
            """, (token_digest(token), now + SESSION_SECONDS, row["username"], row["password_hash"]))
            if not inserted.rowcount:
                raise denied
            if previous_token:
                conn.execute("DELETE FROM auth_sessions WHERE token_hash=?", (token_digest(previous_token),))
        return token, {"username": row["username"]}

    def user(self, token: str | None):
        if not token or len(token) != 43:
            return None
        with self.store.connection() as conn:
            row = conn.execute("""
                SELECT a.username FROM auth_sessions s
                JOIN auth_accounts a ON a.slot=s.account_slot
                WHERE a.slot='owner' AND s.token_hash=? AND s.expires_at>?
            """, (token_digest(token), int(time()))).fetchone()
            return dict(row) if row else None

    def logout(self, token: str | None):
        if token and len(token) == 43:
            with self.store.connection(write=True) as conn:
                conn.execute("DELETE FROM auth_sessions WHERE token_hash=?", (token_digest(token),))
