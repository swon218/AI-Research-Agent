from time import time

import httpx
import pytest

from app.config import Settings
from app.main import create_app
from app.services import auth
from app.services.store import Store
from tests.fixtures import FIXTURE_PASSWORD, FIXTURE_USERNAME


def credentials(username=FIXTURE_USERNAME, password=FIXTURE_PASSWORD):
    return {"username": username, "password": password}


def client_for(app):
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="https://research.test")


async def test_private_api_and_independent_sessions_for_one_account(tmp_path):
    origin = "https://research.test"
    app = create_app(Settings(tmp_path / "workspace.sqlite3", origins=(origin,), auth_cookie_secure=True))
    async with app.router.lifespan_context(app), client_for(app) as owner, client_for(app) as professor:
        assert (await owner.get("/api/health")).json() == {"status": "ok"}
        assert (await owner.get("/api/auth/session")).json() == {"user": None}
        private_requests = (
            ("GET", "/api/conversations"), ("POST", "/api/conversations"),
            ("DELETE", "/api/conversations/unknown"), ("GET", "/api/conversations/unknown/events"),
            ("GET", "/api/graphs/adk"), ("GET", "/api/runs/unknown"),
            ("POST", "/api/runs/unknown/answer"),
        )
        for method, path in private_requests:
            response = await owner.request(method, path)
            assert response.status_code == 401, (path, response.text)
            assert response.headers["cache-control"] == "no-store"
        assert (await owner.post("/api/auth/signup", json=credentials())).status_code == 404
        assert (await owner.post("/api/auth/login", json=credentials())).status_code == 401

        service = app.state.auth
        service.set_account(FIXTURE_USERNAME, FIXTURE_PASSWORD)
        wrong = await owner.post("/api/auth/login", json=credentials(password="wrong-password"))
        unknown = await owner.post("/api/auth/login", json=credentials(username="missing-account"))
        assert wrong.status_code == unknown.status_code == 401
        assert wrong.json() == unknown.json()
        malformed = await owner.post("/api/auth/login", json={"password": FIXTURE_PASSWORD})
        assert malformed.status_code == 422 and FIXTURE_PASSWORD not in malformed.text

        evil = {"Origin": "https://foreign.test"}
        assert (await owner.post("/api/auth/login", json=credentials(), headers=evil)).status_code == 403
        signed_in = await owner.post("/api/auth/login", json=credentials(), headers={"Origin": origin})
        user = {"username": FIXTURE_USERNAME}
        assert signed_in.json() == {"user": user}
        assert signed_in.headers["access-control-allow-origin"] == origin
        assert signed_in.headers["access-control-allow-credentials"] == "true"
        cookie = signed_in.headers["set-cookie"].lower()
        assert all(flag in cookie for flag in ("httponly", "samesite=lax", "secure", "path=/api", "max-age=43200"))
        token = owner.cookies[auth.SESSION_COOKIE]
        with service.store.connection() as conn:
            assert conn.execute("SELECT token_hash FROM auth_sessions").fetchone()[0] == auth.token_digest(token)
            salt, password_hash = conn.execute("SELECT salt, password_hash FROM auth_accounts WHERE slot='owner'").fetchone()
            assert password_hash == auth.derive_password(FIXTURE_PASSWORD, salt)

        assert (await owner.get("/api/graphs/adk")).status_code == 200
        new = await owner.post("/api/conversations", json={"mode": "compare"}, headers={"Origin": origin})
        assert new.status_code == 201
        conversation_id = new.json()["id"]
        assert (await owner.delete(f"/api/conversations/{conversation_id}", headers=evil)).status_code == 403
        assert (await owner.post("/api/auth/logout", headers={"Sec-Fetch-Site": "cross-site"})).status_code == 403

        signed_in = await professor.post("/api/auth/login", json=credentials())
        assert signed_in.json() == {"user": user}
        assert professor.cookies[auth.SESSION_COOKIE] != token
        assert (await professor.get("/api/conversations")).json()[0]["id"] == conversation_id
        assert (await owner.get("/api/auth/session")).json() == {"user": user}
        assert (await owner.post("/api/auth/logout")).status_code == 204
        assert (await owner.get("/api/auth/session")).json() == {"user": None}
        assert service.user(token) is None
        assert (await professor.get("/api/conversations")).json()[0]["id"] == conversation_id


async def test_legacy_database_preserves_owner_login_and_retires_professor(tmp_path):
    settings = Settings(tmp_path / "legacy.sqlite3")
    store = Store(settings.database)
    store.setup()
    conversation_id = store.create("compare")["id"]
    legacy_password = "fixture-professor-only-password"
    owner_token = "o" * 43
    professor_token = "p" * 43
    with store.connection(write=True) as conn:
        conn.execute("""
            CREATE TABLE auth_accounts (
                slot TEXT PRIMARY KEY CHECK (slot IN ('owner', 'professor')),
                username TEXT NOT NULL UNIQUE, salt BLOB NOT NULL, password_hash BLOB NOT NULL
            )
        """)
        conn.execute("""
            CREATE TABLE auth_sessions (
                token_hash BLOB PRIMARY KEY,
                account_slot TEXT NOT NULL REFERENCES auth_accounts(slot) ON DELETE CASCADE,
                expires_at INTEGER NOT NULL
            )
        """)
        for slot, username, password, token in (
            ("owner", FIXTURE_USERNAME, FIXTURE_PASSWORD, owner_token),
            ("professor", "fixture-professor", legacy_password, professor_token),
        ):
            salt = slot.encode()
            conn.execute("INSERT INTO auth_accounts VALUES (?, ?, ?, ?)",
                         (slot, username, salt, auth.derive_password(password, salt)))
            conn.execute("INSERT INTO auth_sessions VALUES (?, ?, ?)",
                         (auth.token_digest(token), slot, int(time()) + 60))

    app = create_app(settings)
    async with app.router.lifespan_context(app), client_for(app) as owner, client_for(app) as professor:
        owner.cookies.set(auth.SESSION_COOKIE, owner_token, domain="research.test", path="/api")
        professor.cookies.set(auth.SESSION_COOKIE, professor_token, domain="research.test", path="/api")
        assert (await owner.get("/api/conversations")).json()[0]["id"] == conversation_id
        assert (await professor.get("/api/conversations")).status_code == 401
        assert (await professor.post("/api/auth/login", json=credentials("fixture-professor", legacy_password))).status_code == 401
        assert (await professor.post("/api/auth/login", json=credentials())).status_code == 200
        with store.connection() as conn:
            assert [row[0] for row in conn.execute("SELECT slot FROM auth_accounts")] == ["owner"]
            assert conn.execute("SELECT COUNT(*) FROM auth_sessions WHERE account_slot='professor'").fetchone()[0] == 0


async def test_sessions_persist_expire_and_revoke_on_rotation(tmp_path):
    settings = Settings(tmp_path / "workspace.sqlite3")
    app = create_app(settings)
    async with app.router.lifespan_context(app), client_for(app) as client:
        app.state.auth.set_account(FIXTURE_USERNAME, FIXTURE_PASSWORD)
        assert (await client.post("/api/auth/login", json=credentials())).status_code == 200
        token = client.cookies[auth.SESSION_COOKIE]

    restarted = create_app(settings)
    async with restarted.router.lifespan_context(restarted), client_for(restarted) as client:
        client.cookies.set(auth.SESSION_COOKIE, token, domain="research.test", path="/api")
        assert (await client.get("/api/auth/session")).json()["user"]["username"] == FIXTURE_USERNAME
        service = restarted.state.auth
        with service.store.connection(write=True) as conn:
            conn.execute("UPDATE auth_sessions SET expires_at=0")
        assert (await client.get("/api/conversations")).status_code == 401
        assert (await client.post("/api/auth/login", json=credentials())).status_code == 200
        with pytest.raises(ValueError, match="6–256"):
            service.set_account("fixture-replacement-account", "x7?Vq")
        assert (await client.get("/api/auth/session")).json()["user"]["username"] == FIXTURE_USERNAME
        service.set_account("fixture-replacement-account", "x7?VqZ")
        assert (await client.get("/api/conversations")).status_code == 401
        assert (await client.post("/api/auth/login", json=credentials())).status_code == 401
        assert (await client.post("/api/auth/login", json=credentials("fixture-replacement-account", "x7?VqZ"))).status_code == 200


async def test_login_attempt_limit(tmp_path, monkeypatch):
    monkeypatch.setattr(auth, "ATTEMPT_LIMIT", 2)
    app = create_app(Settings(tmp_path / "workspace.sqlite3"))
    async with app.router.lifespan_context(app), client_for(app) as client:
        app.state.auth.set_account(FIXTURE_USERNAME, FIXTURE_PASSWORD)
        for _ in range(2):
            assert (await client.post("/api/auth/login", json=credentials(password="incorrect"))).status_code == 401
        blocked = await client.post("/api/auth/login", json=credentials())
        assert blocked.status_code == 429
        assert 0 < int(blocked.headers["retry-after"]) <= auth.ATTEMPT_WINDOW
