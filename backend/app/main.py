import logging
from contextlib import AsyncExitStack, asynccontextmanager

import httpx
from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from google import genai
from google.genai import types
from langgraph.checkpoint.sqlite.aio import AsyncSqliteSaver

from adk_agent.agent import AdkEngine
from app.api import public_router, router
from app.api.auth import router as auth_router
from app.config import Settings
from app.services.auth import AuthService
from app.services.runs import RunManager
from app.services.search import TavilySearch
from app.services.store import Store
from langgraph_agent.agent import LangGraphEngine


def create_app(settings=None, *, gemini_fixture=None, search_transport=None):
    settings = settings or Settings.load()
    if "*" in settings.origins:
        raise ValueError("ALLOWED_ORIGINS에는 로그인에 사용할 정확한 웹 주소를 지정해야 합니다.")

    @asynccontextmanager
    async def lifespan(application):
        # Library debug traces can include HTTP payloads and request configuration.
        for name in ("google.adk", "google_genai", "httpx", "httpcore", "httpx2", "httpcore2"):
            logging.getLogger(name).setLevel(logging.CRITICAL)
        store = Store(settings.database)
        store.setup()
        auth = AuthService(store)
        auth.setup()
        application.state.auth = auth
        checkpoint = settings.database.with_name(settings.database.name + ".langgraph.sqlite3")
        async with AsyncExitStack() as stack:
            saver = await stack.enter_async_context(AsyncSqliteSaver.from_conn_string(str(checkpoint)))
            await saver.setup()
            http = await stack.enter_async_context(httpx.AsyncClient(timeout=20, transport=search_transport))
            search = TavilySearch(http, settings.tavily_key)
            gemini = gemini_fixture
            if gemini is None and settings.google_key:
                gemini = genai.Client(
                    api_key=settings.google_key, vertexai=False,
                    http_options=types.HttpOptions(timeout=45000, retry_options=types.HttpRetryOptions(attempts=1)),
                )
                stack.callback(gemini.close)
                stack.push_async_callback(gemini.aio.aclose)
            adk = AdkEngine(settings, gemini, search)
            stack.push_async_callback(adk.close)
            langgraph = LangGraphEngine(settings, gemini, search, saver)
            manager = RunManager(settings, store, {"adk": adk, "langgraph": langgraph})
            application.state.manager = manager
            stack.push_async_callback(manager.close)
            await manager.cleanup_deleted_runs()
            yield

    app = FastAPI(title="Research Agent Lab", version="0.1.0", lifespan=lifespan,
                  docs_url=None, redoc_url=None, openapi_url=None)
    app.state.fixture_mode = gemini_fixture is not None
    app.state.cookie_secure = settings.auth_cookie_secure

    @app.middleware("http")
    async def protect_api(request: Request, call_next):
        if not request.url.path.startswith("/api/"):
            return await call_next(request)
        origin = request.headers.get("origin")
        foreign_origin = origin is not None and origin not in settings.origins
        cross_site = origin is None and request.headers.get("sec-fetch-site") == "cross-site"
        if request.method in ("POST", "DELETE") and (foreign_origin or cross_site):
            return JSONResponse(status_code=403, content={"detail": "허용된 웹 주소에서 다시 시도해 주세요."},
                                headers={"Cache-Control": "no-store"})
        response = await call_next(request)
        response.headers.setdefault("Cache-Control", "no-store")
        return response

    app.add_middleware(CORSMiddleware, allow_origins=list(settings.origins), allow_methods=["GET", "POST", "DELETE"],
                       allow_headers=["Content-Type", "Last-Event-ID"], allow_credentials=True)
    app.include_router(public_router)
    app.include_router(auth_router)
    app.include_router(router)

    @app.exception_handler(RequestValidationError)
    async def invalid_input(request, error):
        if request.url.path == "/api/auth/login":
            return JSONResponse(status_code=422, content={"detail": "아이디와 비밀번호의 입력 형식을 확인해 주세요."})
        return JSONResponse(status_code=422, content={"detail": "입력 형식을 확인해 주세요. 질문과 답변은 1–6,000자입니다."})

    return app


app = create_app()
