"""Explicit localhost QA entry point. The service entry point is app.main:app."""
import argparse
from pathlib import Path

import uvicorn

from app.config import Settings
from app.main import create_app
from app.services.auth import AuthService
from app.services.store import Store
from tests.fixtures import FIXTURE_PASSWORD, FIXTURE_USERNAME, Providers


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, default=8000)
    parser.add_argument("--frontend-port", type=int, default=5173)
    args = parser.parse_args()
    providers = Providers(slow=0.35)
    filename = "browser.sqlite3" if args.port == 8000 else f"browser-{args.port}.sqlite3"
    database = Path(__file__).resolve().parents[2] / ".qa" / filename
    auth = AuthService(Store(database))
    auth.setup()
    auth.set_account(FIXTURE_USERNAME, FIXTURE_PASSWORD)
    origins = (f"http://127.0.0.1:{args.frontend_port}", f"http://localhost:{args.frontend_port}")
    settings = Settings(database, google_key="gemini-qa-secret", tavily_key="tavily-qa-secret", origins=origins)
    app = create_app(settings, gemini_fixture=providers.gemini, search_transport=providers.tavily)
    uvicorn.run(app, host="127.0.0.1", port=args.port, timeout_graceful_shutdown=3)
