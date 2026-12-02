import asyncio
from time import monotonic
from typing import Annotated

from fastapi import APIRouter, Depends, Header, Query, Request
from fastapi.responses import Response, StreamingResponse

from app.api.auth import optional_user, require_user
from app.schemas import ClarificationAnswer, ConversationCreate, Engine, QuestionRequest
from app.services.store import json_data

public_router = APIRouter(prefix="/api")
router = APIRouter(prefix="/api", dependencies=[Depends(require_user)])


@public_router.get("/health")
async def health(request: Request):
    if optional_user(request) is None:
        return {"status": "ok"}
    settings = request.app.state.manager.settings
    return {"status": "ok", "ready": not settings.missing, "missing": settings.missing,
            "model": settings.model, "timezone": "Asia/Seoul", "fixture": request.app.state.fixture_mode}


@router.get("/graphs/{engine}")
async def graph(engine: Engine, request: Request):
    return await request.app.state.manager.engines[engine].structure()


@router.get("/conversations")
async def list_conversations(request: Request):
    return request.app.state.manager.store.list_conversations()


@router.post("/conversations", status_code=201)
async def create_conversation(data: ConversationCreate, request: Request):
    return request.app.state.manager.store.create(data.mode)


@router.get("/conversations/{conversation_id}")
async def get_conversation(conversation_id: str, request: Request):
    return request.app.state.manager.store.conversation(conversation_id)


@router.delete("/conversations/{conversation_id}", status_code=204)
async def delete_conversation(conversation_id: str, request: Request):
    await request.app.state.manager.delete_conversation(conversation_id)
    return Response(status_code=204)


@router.post("/conversations/{conversation_id}/runs", status_code=202)
async def start_runs(conversation_id: str, data: QuestionRequest, request: Request):
    manager = request.app.state.manager
    manager.ensure_configured()
    runs = manager.store.start(conversation_id, manager.settings.redact(data.question), data.engine, manager.settings.model)
    for run in runs:
        manager.schedule(run)
    return runs


@router.get("/runs/{run_id}")
async def get_run(run_id: str, request: Request):
    return request.app.state.manager.store.run(run_id)


@router.post("/runs/{run_id}/answer", status_code=202)
async def answer(run_id: str, data: ClarificationAnswer, request: Request):
    manager = request.app.state.manager
    manager.ensure_configured()
    run = manager.store.claim_answer(run_id, manager.settings.redact(data.answer), manager.settings.model)
    manager.schedule(run, resume=True)
    return run


@router.post("/runs/{run_id}/retry", status_code=202)
async def retry(run_id: str, request: Request):
    manager = request.app.state.manager
    manager.ensure_configured()
    run = manager.store.retry(run_id, manager.settings.model)
    manager.schedule(run)
    return run


@router.get("/runs/{run_id}/events")
async def run_events(run_id: str, request: Request, after: Annotated[int, Query(ge=0)] = 0):
    store = request.app.state.manager.store
    store.run(run_id)
    return store.events(column="run_id", identifier=run_id, after=after)


@router.get("/conversations/{conversation_id}/events")
async def conversation_events(
    conversation_id: str, request: Request, after: Annotated[int, Query(ge=0)] = 0,
    last_event_id: Annotated[int | None, Header(ge=0)] = None,
):
    store = request.app.state.manager.store
    store.conversation(conversation_id)

    async def stream():
        cursor = max(after, last_event_id or 0)
        heartbeat = monotonic()
        auth_checked_at = heartbeat
        yield ": connected\n\n"
        while not await request.is_disconnected():
            events = store.events(column="conversation_id", identifier=conversation_id, after=cursor)
            now = monotonic()
            if events or now - auth_checked_at >= 5:
                if optional_user(request) is None:
                    yield "event: auth_required\ndata: {}\n\n"
                    return
                auth_checked_at = now
            if events:
                cursor = events[-1]["id"]
                payload = {"events": events, "conversation": store.conversation(conversation_id)}
                yield f"id: {cursor}\nevent: update\ndata: {json_data(payload)}\n\n"
                heartbeat = monotonic()
                if len(events) == 100:
                    continue
            elif not store.conversation_exists(conversation_id):
                yield "event: conversation_deleted\ndata: {}\n\n"
                return
            if monotonic() - heartbeat >= 10:
                yield ": heartbeat\n\n"
                heartbeat = monotonic()
            await asyncio.sleep(0.25)

    return StreamingResponse(stream(), media_type="text/event-stream",
                             headers={"Cache-Control": "no-store, no-transform", "X-Accel-Buffering": "no"})
